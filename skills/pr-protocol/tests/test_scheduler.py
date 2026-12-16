"""Exercise routing without sending a message, starting a seat or touching a live forge."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

S=Path(__file__).resolve().parents[1]/"scripts"
sys.path.insert(0,str(S))
import aos_binding as binding
import aos_scheduler as sched
import aos_effects
import aos_next
import aos_reservation as reservations
import aos_state as state


@pytest.fixture
def data(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AOS_DIR",str(tmp_path/"fleet"))
    monkeypatch.setenv("AOS_RUNTIME","unknown")
    monkeypatch.setenv("AOS_T3","1")
    state.init("example/example","local")
    return state.read()


def command(*args,code=0):
    r=subprocess.run([sys.executable,S/"aos_scheduler.py",*args],text=True,capture_output=True)
    assert r.returncode==code,(r.stdout,r.stderr)
    return r.stdout.strip()


def register(data,role="pr-work-on-issue",**scope):
    s=binding.assign(data,role,None,None,**scope)
    binding.start(data,s,binding.runtime({}),{})
    return s


def use(monkeypatch,seat):
    for key,value in dict(AOS_AGENT=seat["id"],AOS_EXECUTION=binding.active(seat)["id"],AOS_SKILL=seat["skill"]).items():
        monkeypatch.setenv(key,value)


def test_standalone_merge_and_status_create_nothing(data):
    before=state.path().read_bytes()
    assert command("admit","merge","--pr","9").startswith("ADMIT|merge|")
    assert command("admit","status").startswith("ADMIT|status|")
    assert state.path().read_bytes()==before
    assert not state.path().with_name("inbox.sqlite3").exists()
    state.path().unlink()
    assert command("admit","merge","--pr","9").startswith("ADMIT|merge|")
    assert not state.path().exists()


@pytest.mark.parametrize("phase",["offered","launching","active","stopping"])
def test_avoid_duplicate_merger(data,phase):
    root=register(data,issue=7)
    data["landing"]={"lease":{"phase":phase,"root":root["id"]}}
    state.save(state.path(),data)
    assert command("admit","merge","--pr","9",code=1).startswith("ADMIT|stop|")
    assert "phase="+phase in command("admit","merge","--pr","9",code=1)
    assert "merger=-" in command("admit","status")
    assert len(state.read()["seats"])==1


def test_director_and_referrals(data,monkeypatch):
    root=register(data,"pr-director")
    use(monkeypatch,root)
    state.save(state.path(),data)
    assert command("admit","merge","--pr","9").startswith("ADMIT|refer|seat="+root["id"])
    assert "ADMIT|stop" in command("admit","director",code=1)
    args=("refer","--thread","origin","--turn","turn","--verified","--digest")
    assert command(*args,"a")=="REFERRAL|accepted"
    assert command(*args,"a")=="REFERRAL|duplicate"
    assert "conflict" in command(*args,"b",code=1)
    assert "origin" not in json.dumps(state.read()["referrals"])
    with pytest.raises(state.Refused): binding.assign(data,"pr-merger",root["id"],"duplicate",pr=9)


def test_concurrent_scope_and_stale_root(data):
    first=register(data,issue=7)
    second=register(data,pr=7)
    assert sched.admit(data,"merge",prs=[7])==("back",second["id"])
    assert sched.admit(data,"merge",prs=[8])==("merge","-")
    assert sched.admit(data,"merge",[7],[7])==("stop","conflict")
    assert sched.admit(data,"item",[7])==("back",first["id"])
    with pytest.raises(state.Refused):register(data,issue=7)
    with pytest.raises(state.Refused):register(data,"pr-director")
    binding.active(first)["ended"]=state.now()
    assert sched.admit(data,"item",[7])[0]=="stop"


def test_reserve_then_bind_and_fence(data,monkeypatch):
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"start",issue=7,terminal="land")
    assert binding.assign(data,"pr-owner",root["id"],"start",issue=7,terminal="land")==owner
    with pytest.raises(state.Refused):binding.assign(data,"pr-owner",root["id"],"again",issue=7,terminal="land")
    with pytest.raises(state.Refused):sched.release(data,root["id"])
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    with pytest.raises(state.Refused):binding.assign(data,"pr-implementer",owner["id"],"write",pr=5)
    rows={5:dict(headRefName="topic",refs={7})}
    with pytest.raises(state.Refused):reservations.bind(data,owner,5,"bad",[7],rows)
    for _ in range(2):reservations.bind(data,owner,5,"topic",[7],rows)
    assert data["assignments"][owner["id"]]["prs"]==[5]
    writer=binding.assign(data,"pr-implementer",owner["id"],"write",pr=5)
    assert writer["parent"]==owner["id"]
    assert sched.admit(data,"merge",prs=[5])[0]=="back"
    data["assignments"][owner["id"]]["frozen"]=True
    with pytest.raises(state.Refused):binding.assign(data,"pr-reviewer",owner["id"],"read",pr=5)


def test_merged_pr_leaves_the_reservation_on_rebind(data,monkeypatch):
    """#298: an owner reused for a follow-up PR on the same issue binds it once the first PR merged."""
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"start",issue=7,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    reservations.bind(data,owner,5,"first",[7],{5:dict(headRefName="first",refs={7})})
    rows={6:dict(headRefName="second",refs={7})}
    with pytest.raises(state.Refused,match="changed"):reservations.bind(data,owner,6,"second",[7],rows,[9])
    data["landing"]={"queue":[dict(pr=5,owner=owner["id"])]}
    with pytest.raises(state.Refused,match="landing outstanding"):reservations.bind(data,owner,6,"second",[7],rows,[5])
    data["landing"]={"queue":[],"lease":dict(pr=5)}
    with pytest.raises(state.Refused,match="landing outstanding"):reservations.bind(data,owner,6,"second",[7],rows,[5])
    data["landing"]={"queue":[]}
    reservations.bind(data,owner,6,"second",[7],rows,[5])
    a=data["assignments"][owner["id"]]
    assert a["prs"]==[6] and a["issues"]==[7]
    assert data["roots"][root["id"]]["prs"]==[6]
    assert sched.admit(data,"merge",prs=[5])==("merge","-")
    assert sched.admit(data,"merge",prs=[6])[0]=="back"


def test_rebind_keeps_the_item_roots_other_work(data,monkeypatch):
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"start",issue=7,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    reservations.bind(data,owner,5,"first",[7],{5:dict(headRefName="first",refs={7})})
    row=data["roots"][root["id"]]
    row["prs"]=sorted(row["prs"]+[8]); row["issues"]=sorted(row["issues"]+[9])
    reservations.bind(data,owner,6,"second",[7],{6:dict(headRefName="second",refs={7})},[5])
    assert (row["prs"],row["issues"])==([6,8],[7,9])
    assert data["assignments"][owner["id"]]["prs"]==[6]
    assert sched.admit(data,"merge",prs=[8])==("back",root["id"])
    assert sched.admit(data,"merge",prs=[5])==("merge","-")


def test_bind_pr_command_reports_released_prs(data,monkeypatch,capsys):
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"start",issue=7,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    reservations.bind(data,owner,5,"first",[7],{5:dict(headRefName="first",refs={7})})
    state.save(state.path(),data)
    seen=[]
    def snapshot(issues,owned,new=()):
        seen.append((list(issues),list(owned),list(new)))
        return [7],{6:dict(headRefName="second",refs={7})},[5]
    monkeypatch.setattr(reservations,"snapshot_owned",snapshot)
    import board_core
    monkeypatch.setattr(board_core,"_REPO","other/repo")
    before=state.path().read_bytes()
    with pytest.raises(state.Refused,match="wrong repository"):
        binding.cli(["bind-pr","--pr","6","--branch","second","--issue","7"])
    assert not seen and state.path().read_bytes()==before
    monkeypatch.setattr(board_core,"_REPO",state.read()["repository"])
    assert binding.cli(["bind-pr","--pr","6","--branch","second","--issue","7"])==0
    assert capsys.readouterr().out.strip()==f"BOUND|{owner['id']}|pr=6|released=5"
    assert seen==[([7],[5],[6])]
    assert state.read()["assignments"][owner["id"]]["prs"]==[6]


@pytest.mark.parametrize("state_,refused,number",[("MERGED",False,5),("CLOSED",False,5),("OPEN",True,5),(None,True,5),("MERGED",True,4)])
def test_owned_snapshot_releases_only_confirmed_closed_prs(monkeypatch,state_,refused,number):
    import board_core
    monkeypatch.setattr(board_core,"open_prs",lambda:[dict(number=6,refs={7})])
    monkeypatch.setattr(board_core,"repo",lambda:"o/r")
    asked=[]
    def view(*args):
        asked.append(args)
        return {"number":number,"state":state_} if state_ else []
    monkeypatch.setattr(board_core,"gh_json",view)
    if refused:
        with pytest.raises(state.Refused,match="missing open PR"):reservations.snapshot_owned([7],[5],[6])
    else:
        issues,rows,done=reservations.snapshot_owned([7],[5],[6])
        assert (issues,set(rows),done)==([7],{6},[5])
    assert [a[:3] for a in asked]==[("pr","view","5")]
    asked.clear()
    # Open owned PRs and the PR being bound are never looked up.
    assert reservations.snapshot_owned([7],[6],[6])[2]==[] and not asked
    with pytest.raises(state.Refused,match="missing open PR"):reservations.snapshot_owned([7],[],[8])


def test_owned_snapshot_reports_a_broken_forge_read(monkeypatch):
    import board_core
    monkeypatch.setattr(board_core,"open_prs",lambda:[])
    monkeypatch.setattr(board_core,"repo",lambda:"o/r")
    def fail(*args):raise board_core.Instrument("down")
    monkeypatch.setattr(board_core,"gh_json",fail)
    with pytest.raises(ValueError,match="PR 5"):reservations.snapshot_owned([7],[5])


def test_reserve_tolerates_a_merged_owner_pr(data,monkeypatch):
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"start",issue=7,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    reservations.bind(data,owner,5,"first",[7],{5:dict(headRefName="first",refs={7})})
    use(monkeypatch,root)
    with pytest.raises(state.Refused,match="changed"):reservations.add_issues(data,root,owner["id"],[8],{},[])
    assert reservations.add_issues(data,root,owner["id"],[8],{},[],[5])==[8]
    assert data["assignments"][owner["id"]]["issues"]==[7,8]
    assert data["assignments"][owner["id"]]["prs"]==[5]


def test_bidirectional_claims():
    rows=[dict(number=10,refs={5,8}),dict(number=11,refs={8})]
    with pytest.raises(state.Refused):reservations.expand(rows,[5],[])
    with pytest.raises(state.Refused):reservations.expand(rows,[],[10])
    with pytest.raises(state.Refused):reservations.expand(rows,[],[12])
    assert reservations.expand(rows,[],[10,11])[0]==[5,8]


@pytest.mark.parametrize("harness",["unknown","claude","grok","codex","antigravity"])
def test_placement(data,harness):
    for t3 in (True,False):
        for nested in (True,False):
            how,delivery,capacity=sched.placement("pr-owner","pr-implementer",t3,harness,nested,False,False)
            assert how==("delegate_task" if t3 and nested else "parent")
            assert (delivery,capacity)==("relay","serial")
    assert sched.placement("pr-director","pr-owner",True,harness,False,True,True)[0]=="thread"
    assert sched.placement("pr-director","pr-ruler",True,harness,False,True,True)[0]=="delegate_task"
    with pytest.raises(state.Refused):sched.placement("pr-director","pr-owner",False,harness,True,True,True)


def test_effect_recovery(data):
    root=register(data,issue=7)
    args=(data,root,binding.active(root))
    params=("launch","child","rev",1)
    key=aos_effects.prepare(*args,*params,"private")
    with pytest.raises(state.Refused,match="pending"):aos_effects.prepare(*args,*params,"private")
    with pytest.raises(state.Refused,match="reused"):aos_effects.prepare(*args,*params,"different")
    with pytest.raises(state.Refused):sched.release(data,root["id"])
    aos_effects.reconcile(*args,key,"absent","verified")
    assert aos_effects.prepare(*args,*params,"private")==key
    aos_effects.reconcile(*args,key,"done","receipt")
    with pytest.raises(state.Refused,match="done"):aos_effects.prepare(*args,*params,"private")
    assert "private" not in json.dumps(data["effects"])
    sched.release(data,root["id"])
    assert not data["roots"] and not data["effects"]


def test_next_requires_evidence(data,monkeypatch):
    root=register(data,pr=5)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"start",pr=5,terminal="land")
    facts={"HEAD":"a"*40+" OPEN","FINDINGS":"open=none acked=none","READY":"yes","SIGNOFF":"ci=SUCCESS","HOLD":"none","CLAIM":"none","VERDICT":"ok"}
    assert aos_next.decide(data,owner,5,facts)[0]=="REVIEW"
    facts["FINDINGS"]="open=12 acked=none"
    assert aos_next.decide(data,owner,5,facts)[0]=="FIX"
    facts["HOLD"]="standing agent=s"
    assert aos_next.decide(data,owner,5,facts)[0]=="WAIT"


def test_unrelated_blocked_row_does_not_require_another_merger(data,monkeypatch,tmp_path):
    import os
    gh=tmp_path/"gh"
    gh.write_text("""#!/bin/sh
echo '{"closingIssuesReferences":[],"body":"Refs #42"}'
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH",str(tmp_path)+os.pathsep+os.environ["PATH"])
    root=register(data,pr=7)
    data["landing"]={"queue":[dict(owner="s-work",root=root["id"],pr=7,issues=[41],after=[99])]}
    state.save(state.path(),data)
    before=state.path().read_bytes()
    assert command("admit","merge","--pr","12").startswith("ADMIT|merge|")
    assert command("admit","merge","--pr","7").startswith("ADMIT|back|")
    assert command("admit","merge","--pr","12","--issue","41",code=1).startswith("ADMIT|stop|")
    gh.write_text("""#!/bin/sh
echo '{"closingIssuesReferences":[],"body":"Refs #41"}'
""")
    assert command("admit","merge","--pr","12",code=1).startswith("ADMIT|stop|")
    assert state.path().read_bytes()==before


def test_no_expanding_item_or_duplicate_writer(data,monkeypatch):
    root=register(data,pr=7)
    use(monkeypatch,root)
    with pytest.raises(state.Refused,match="outside root"):
        binding.assign(data,"pr-owner",root["id"],"scope",pr=7,issue=99,terminal="land")
    owner=binding.assign(data,"pr-owner",root["id"],"narrow",pr=7,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    w=binding.assign(data,"pr-implementer",owner["id"],"once",pr=7)
    assert binding.assign(data,"pr-implementer",owner["id"],"once",pr=7)==w
    with pytest.raises(state.Refused,match="existing writer"):
        binding.assign(data,"pr-implementer",owner["id"],"twice",pr=7)


def test_implicit_link_routes_to_current_issue_root(data,monkeypatch,tmp_path):
    import os
    root=register(data,issue=41)
    state.save(state.path(),data)
    gh=tmp_path/"gh"
    gh.write_text("""#!/bin/sh
echo '{"closingIssuesReferences":[{"number":39}],"body":"Refs #41"}'
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH",str(tmp_path)+":"+os.environ["PATH"])
    assert command("admit","merge","--pr","12").startswith("ADMIT|back|seat="+root["id"])
    gh.write_text("#!/bin/sh\nexit 1\n")
    assert "INSTRUMENT" in command("admit","merge","--pr","12",code=2)


def test_stack_reservation_and_inherited_controls(data,monkeypatch):
    root=register(data,pr=7,additionalPrs=[8],issue=4,additionalIssues=[5])
    use(monkeypatch,root)
    assert sched.admit(data,"merge",prs=[8])==("back",root["id"])
    owner=binding.assign(data,"pr-owner",root["id"],"stack",terminal="land",pr=7,
                         additionalPrs=[8],issue=4,additionalIssues=[5])
    binding.start(data,owner,binding.runtime({}),{})
    use(monkeypatch,owner)
    assert data["assignments"][owner["id"]]["prs"]==[7,8]
    writer=binding.assign(data,"pr-implementer",owner["id"],"write",pr=8)
    assert writer["issues"]==[4,5]
    with pytest.raises(state.Refused,match="outside root reservation"):
        reservations.bind(data,owner,9,"topic",[4],{9:dict(headRefName="topic",refs={4,6})})
    with pytest.raises(state.Refused,match="distinct stack"):
        binding.assign(data,"pr-reviewer",owner["id"],"read",pr=7,additionalPrs=[8])


def test_supervisor_folds_issue_into_owner_reservation(data,monkeypatch,capsys):
    root=register(data,"pr-coordinator")
    data["roots"]["s-other"]=dict(kind="item",issues=[30],prs=[])
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"fold",issue=7,terminal="land")
    rival=binding.assign(data,"pr-owner",root["id"],"rival",issue=9,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    data["assignments"][owner["id"]]["prs"]=[5]
    rows={5:dict(headRefName="topic",refs={7})}
    assert reservations.add_issues(data,root,owner["id"],[7,8],rows,[5])==[8]
    assert data["assignments"][owner["id"]]["issues"]==[7,8] and owner["issues"]==[7,8]
    assert reservations.add_issues(data,root,owner["id"],[8],rows,[5])==[]
    with pytest.raises(state.Refused,match="another assignment"):reservations.add_issues(data,root,owner["id"],[9],rows,[5])
    with pytest.raises(state.Refused,match="another root"):reservations.add_issues(data,root,owner["id"],[30],rows,[5])
    with pytest.raises(state.Refused,match="supervisor"):reservations.add_issues(data,rival,owner["id"],[10],rows,[5])
    with pytest.raises(state.Refused,match="owner PRs changed"):reservations.add_issues(data,root,owner["id"],[10],rows,[])
    with pytest.raises(state.Refused,match="active owner"):reservations.add_issues(data,root,root["id"],[10],rows,[5])
    data["assignments"][owner["id"]]["frozen"]=True
    with pytest.raises(state.Refused,match="reconciliation"):reservations.add_issues(data,root,owner["id"],[10],rows,[5])
    data["assignments"][owner["id"]].pop("frozen")
    data["assignments"][rival["id"]]["terminal"]="review"
    with pytest.raises(state.Refused,match="review only"):reservations.add_issues(data,root,rival["id"],[10],rows,[])
    data["assignments"][rival["id"]]["terminal"]="land"
    assert data["assignments"][owner["id"]]["issues"]==[7,8]
    # Through the command: the forge snapshot refuses an issue another open PR links.
    state.save(state.path(),data)
    seen=[]
    def snapshot(issues,prs,new=()):
        seen.append((list(issues),list(prs)))
        if 11 in issues:raise state.Refused("reconcile linked PRs 6")
        return sorted(set(issues)|{7}),rows,[]
    monkeypatch.setattr(reservations,"snapshot_owned",snapshot)
    import board_core
    monkeypatch.setattr(board_core,"_REPO","example/example")
    assert binding.cli(["reserve","--seat",owner["id"],"--add-issue","10"])==0
    assert capsys.readouterr().out.strip()==f"RESERVED|{owner['id']}|issues=7,8,10"
    assert seen==[([10],[5])]
    with pytest.raises(state.Refused,match="reconcile linked"):
        binding.cli(["reserve","--seat",owner["id"],"--add-issue","11"])
    assert state.read()["assignments"][owner["id"]]["issues"]==[7,8,10]


def test_item_root_widens_with_a_fold(data,monkeypatch):
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"fold",issue=7,terminal="land")
    assert reservations.add_issues(data,root,owner["id"],[8],{},[])==[8]
    assert data["roots"][root["id"]]["issues"]==[7,8]
    assert sched.admit(data,"item",[8])==("back",root["id"])


def fleet_cmd(*args,code=0):
    r=subprocess.run([sys.executable,S/"aos-fleet.py",*map(str,args)],text=True,capture_output=True)
    assert r.returncode==code,(args,r.stdout,r.stderr)
    return r.stdout.strip()


@pytest.fixture
def fold(data,monkeypatch):
    for var in ("T3CODE_THREAD_ID","CLAUDE_CODE_SESSION_ID","CODEX_THREAD_ID","CODEX_SESSION_ID","AOS_SUBAGENT_ID"):
        monkeypatch.delenv(var,raising=False)
    root=register(data,"pr-coordinator")
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"fold",issue=7,terminal="land")
    binding.start(data,owner,binding.runtime({}),{})
    data["assignments"][owner["id"]]["prs"]=[5]
    owner["prs"]=[5]
    use(monkeypatch,owner)
    writer=binding.assign(data,"pr-implementer",owner["id"],"write",pr=5)
    binding.start(data,writer,binding.runtime({}),{})
    use(monkeypatch,root)
    state.save(state.path(),data)
    return root,owner,writer


@pytest.mark.parametrize("scope",["seat","pr"])
def test_fold_respects_supervisor_and_pr_pauses(fold,scope):
    root,owner,_=fold
    fleet_cmd("pause",*(("--seat",root["id"]) if scope=="seat" else ("--pr",5)),"stop")
    d=state.read()
    before=json.loads(json.dumps(d))
    with pytest.raises(state.Refused,match="blocked"):
        reservations.add_issues(d,root,owner["id"],[8],{5:dict(refs={7})},[5])
    assert d==before


def test_paused_item_root_does_not_widen(data,monkeypatch):
    for var in ("T3CODE_THREAD_ID","CLAUDE_CODE_SESSION_ID","CODEX_THREAD_ID","CODEX_SESSION_ID","AOS_SUBAGENT_ID"):
        monkeypatch.delenv(var,raising=False)
    root=register(data,issue=7)
    use(monkeypatch,root)
    owner=binding.assign(data,"pr-owner",root["id"],"fold",issue=7,terminal="land")
    state.save(state.path(),data)
    fleet_cmd("pause","--seat",root["id"],"stop")
    d=state.read()
    before=json.loads(json.dumps(d))
    with pytest.raises(state.Refused,match="blocked"):
        reservations.add_issues(d,d["seats"][root["id"]],owner["id"],[8],{},[])
    assert d==before


def test_fold_at_the_queued_head_enqueues_again(fold,monkeypatch):
    import aos_review
    root,owner,_=fold
    monkeypatch.setattr(aos_review,"verify",lambda *a:None)
    head="a"*40
    facts={"HEAD":head+" OPEN","FINDINGS":"open=none acked=none","READY":"yes","SIGNOFF":"ci=SUCCESS",
           "HOLD":"none","CLAIM":"none","VERDICT":"ok"}
    d=state.read()
    row=dict(owner=owner["id"],pr=5,head=head,issues=[7])
    d["landing"]={"queue":[row]}
    assert aos_next.decide(d,d["seats"][owner["id"]],5,facts)==("WAIT","queued")
    reservations.add_issues(d,d["seats"][root["id"]],owner["id"],[8],{5:dict(refs={7})},[5])
    assert aos_next.decide(d,d["seats"][owner["id"]],5,facts)==("ENQUEUE","verified")
    row["issues"]=[7,8]  # the same-head enqueue refreshes the row in place
    assert aos_next.decide(d,d["seats"][owner["id"]],5,facts)==("WAIT","queued")


def test_fold_reaches_a_dispatched_writer(fold):
    root,owner,writer=fold
    with state.transaction() as d:
        reservations.add_issues(d,d["seats"][root["id"]],owner["id"],[8],{5:dict(refs={7})},[5])
    assert state.read()["seats"][writer["id"]]["issues"]==[7,8]
    fleet_cmd("hold","--issue",8,"--action","commit","wait")
    d=state.read()
    with pytest.raises(state.Refused,match="blocked"):
        aos_effects.prepare(d,d["seats"][writer["id"]],binding.active(d["seats"][writer["id"]]),"commit","t","r",1,pr=5)
    aos_effects.prepare(d,d["seats"][writer["id"]],binding.active(d["seats"][writer["id"]]),"push","t","r",1,pr=5)


def test_fold_refuses_a_wrong_repository_before_the_forge_read(fold,monkeypatch):
    import board_core
    root,owner,_=fold
    monkeypatch.setattr(board_core,"_REPO","other/repo")
    monkeypatch.setattr(reservations,"snapshot_owned",lambda *a:pytest.fail("forge read"))
    with pytest.raises(state.Refused,match="wrong repository"):
        binding.cli(["reserve","--seat",owner["id"],"--add-issue","8"])
    assert state.read()["assignments"][owner["id"]]["issues"]==[7]


def test_fold_refuses_a_completed_owner(fold):
    root,owner,_=fold
    d=state.read()
    d["seats"][owner["id"]]["status"]="completed"
    with pytest.raises(state.Refused,match="active owner"):
        reservations.add_issues(d,root,owner["id"],[8],{5:dict(refs={7})},[5])


def test_fold_refuses_when_the_owner_bound_a_pr_after_the_snapshot(fold):
    root,owner,_=fold
    d=state.read()
    d["assignments"][owner["id"]]["prs"]=[5,6]
    rows={5:dict(refs={7}),6:dict(refs={7})}
    with pytest.raises(state.Refused,match="owner PRs changed"):
        reservations.add_issues(d,root,owner["id"],[8],rows,[5])

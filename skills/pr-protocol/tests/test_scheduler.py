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
    for worker in ("pr-owner","pr-coordinator","pr-designer"):
        assert sched.placement("pr-director",worker,True,harness,False,True,True)[0]=="thread"
    for root in ("pr-director","pr-coordinator","pr-work-on-issue"):
        assert sched.placement(root,"pr-merger",True,harness,False,False,False)==("delegate_task","relay","serial")
        assert sched.placement(root,"pr-merger",True,harness,True,True,True)==("delegate_task","direct","parallel")
    for root in ("pr-coordinator","pr-work-on-issue"):
        assert sched.placement(root,"pr-merger",False,harness,False,False,False)[0]==("Agent" if harness=="claude" else "subagent")
    with pytest.raises(state.Refused):sched.placement("pr-director","pr-merger",False,harness,False,False,False)
    assert sched.placement("pr-director","pr-ruler",True,harness,False,True,True)[0]=="delegate_task"
    with pytest.raises(state.Refused):sched.placement("pr-director","pr-owner",False,harness,True,True,True)


def test_delegated_merger_protects_the_root():
    supervisor=(S.parent/"references/scheduling.md").read_text().split("## Landing supervisor")[1]
    merger=(S.parents[1]/"pr-merger/SKILL.md").read_text()
    runtime=(S.parent/"runtime/t3.md").read_text()
    for text in (supervisor,merger,runtime):
        assert "pr-work-on-issue" in text and "--settle-ok" in text and "final PR" in text
    assert "Only pr-work-on-issue may authorize" in supervisor
    assert "Never use it under a director or queue" in merger
    assert "GUARD|stop" in supervisor and "Claim nothing until the guard clears" in supervisor
    assert "delegate one child per generation" in supervisor and "verify the task" in supervisor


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


@pytest.mark.parametrize("changed",["head","phase","repository","mergeable"])
def test_observation_rejects_broken_or_moved_pr(monkeypatch,changed):
    import aos_review
    head="b"*40
    monkeypatch.setattr(aos_next,"status",lambda _:{"HEAD":head+" OPEN"})
    view=dict(headRefOid=head,state="OPEN",mergeable="MERGEABLE")
    if changed=="head":view["headRefOid"]="c"*40
    if changed=="phase":view["state"]="CLOSED"
    if changed=="mergeable":view.pop("mergeable")
    monkeypatch.setattr(aos_review,"command",lambda *a: ("wrong" if changed=="repository" else "org/repo")
                        if a[1]=="repo" else json.dumps(view))
    with pytest.raises(ValueError if changed=="mergeable" else state.Refused):
        aos_next.observe({"repository":"org/repo"},{},7)

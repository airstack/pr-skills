"""Drive real seat and loader commands in a disposable consumer."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

S=Path(__file__).resolve().parents[1]/"scripts"
sys.path.insert(0,str(S))
import aos_tags  # noqa: E402


@pytest.fixture
def fleet(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path/".git").mkdir()
    monkeypatch.setenv("CODEX_SESSION_ID","codex-session")
    monkeypatch.setenv("CODEX_THREAD_ID","native-thread")
    monkeypatch.setenv("AOS_DIR",str(tmp_path/"fleet"))
    monkeypatch.setenv("AOS_T3","1")
    def call(*args,rc=0,stdin="",**overrides):
        file="aos_seats.py"
        if args[0].startswith("pr-"):
            file="aos-read-protocol.py"
            args=(*args,"--max-chars","1000000")
        if args[0]=="hook":
            args=args[1:]
            file="aos-seat-hook.py"
        result=subprocess.run([sys.executable,str(S/file),*args],capture_output=True,text=True,input=stdin,env={**os.environ,**overrides})
        assert result.returncode==rc,result.stdout[:1000]+result.stderr
        return result.stdout
    call("init","example/example","--alias","build")
    return call


def binding(call,*args):
    raw=call(*args)
    line=next(x for x in raw.splitlines() if x.startswith("BINDING|"))
    return dict(x.split("=",1) for x in line.split("|")[1:])


def test_dispatch_and_recovery(fleet,monkeypatch):
    root=binding(fleet,"pr-director","--new","--model","astra","--effort","medium")
    for k,v in [("AOS_AGENT","seat"),("AOS_EXECUTION","execution"),("AOS_SKILL","skill")]:
        monkeypatch.setenv(k,root[v])
    args=["assign","pr-coordinator","--parent",root["seat"],"--lane","platform","--board","7","--request","one"]
    out=fleet(*args)
    assert out==fleet(*args)
    assert "reused" in fleet(*args,"--model","other",rc=1)
    child=out.strip().split("|")[1]
    assert "REFUSED" in fleet("pr-implementer","--seat",child,rc=1)
    coord=binding(fleet,"pr-coordinator","--seat",child)
    assert coord["lane"]=="platform" and coord["mode"]=="board"
    assert "RECOVER|board" in fleet("pr-coordinator","--seat",child,"--recover")
    assert "duplicate" in fleet("pr-coordinator","--seat",child,CODEX_SESSION_ID="other",rc=1)
    assert "REFUSED" in fleet("whoami",AOS_AGENT="",AOS_EXECUTION="",rc=1)
    seat=json.loads(fleet("show","--seat",child))["seat"]
    assert len(seat["executions"])==1
    assert seat["executions"][0]["codexThread"]=="native-thread"
    assert "REFUSED" in fleet(*args,AOS_EXECUTION="stale",rc=1)


def test_codex_hooks_optional_and_idempotent(fleet):
    assert "REFUSED" in fleet("pr-implementer",rc=1)
    b=binding(fleet,"pr-implementer","--new")
    def emit(event):
        return fleet("hook","--harness","codex",event,stdin=json.dumps(dict(session_id="codex-session",hook_event_name=event)))
    assert emit("PreCompact")==""
    hint = json.loads(emit("PostCompact"))["systemMessage"]
    assert f" pr-implementer --seat {b['seat']} --recover" in hint
    assert "aos-read-protocol.py" in hint or "aos protocol" in hint
    assert emit("PostCompact")==""
    assert fleet("end","--seat",b["seat"],AOS_AGENT=b["seat"],AOS_EXECUTION=b["execution"],AOS_SKILL=b["skill"])
    assert emit("PostCompact")==""


def test_v1_aliases_and_v2_target(fleet):
    import aos_state
    import board_core
    with aos_state.transaction() as d:
        d["seats"]["s-recovery"]=dict(skill="pr-review-owner",executions=[])
    rows=[]
    def post(action,owner,other=""):
        rows.append(dict(id=len(rows)+1,created_at="now",body=f"<!-- @aos action={action} skill=pr-review-owner agent={owner} {other}-->"))
    for owner in ("a","b"):
        for act in ("review-claim","hold"):
            post(act,f"{owner}[pr-review-owner|opus:high]@box")
    first=board_core.acts(rows)[0]["agent"]
    assert first.startswith("hist-")
    for act in ("review-release","hold-clear"):
        post(act,"s-recovery",f"for={first} v=2 ")
    events=board_core.acts(rows)
    assert events[-1]["fields"]["for"]==first
    assert events[2]["agent"]!=first
    assert len(aos_state.read()["history"])==2
    with pytest.raises(ValueError):
        aos_tags.normalize("<!-- @aos action=hold agent=x v=3 -->",d)


def test_footer_boundary():
    tag="<!-- @aos action=hold agent=s-id v=2 -->"
    fence="<!-- @aos-sig -->text<!-- @aos-sig-end -->"
    body=tag+"\r\nquoted "+fence+"\r\nkeep"
    assert aos_tags.clean(body+"\r\n"+fence)==body
    assert aos_tags.clean(body+"\n<!-- @aos-sig -->open")==body+"\n<!-- @aos-sig -->open"
    assert aos_tags.clean("plain\n"+fence)=="plain\n"+fence


def test_verified_continuation_preserves_execution_join(fleet):
    previous=binding(fleet,"pr-coordinator","--new","--issue","7")
    sid=previous["seat"]
    assert "REFUSED" in fleet("pr-coordinator","--new","--pr","5",rc=1)
    out=fleet("continue","--seat",sid,"--execution",previous["execution"],"--routing-verified",CODEX_SESSION_ID="next")
    assert "BINDING|" in out
    assert "duplicate" in fleet("pr-coordinator","--seat",sid,rc=1)
    current=json.loads(fleet("show","--execution",previous["execution"]))["seat"]
    before,after=current["executions"]
    assert before["ended"] and after["id"]!=before["id"]
    assert after["id"] in fleet("pr-coordinator","--seat",sid,CODEX_SESSION_ID="next")


def test_authority_and_footer_validation(fleet):
    import aos_state
    d=aos_state.read()
    line=aos_state.header(d)
    aos_state.validate_board(dict(body="beat\n"+line),d)
    for body in [line,"beat\nwrong", "beat\n"+line+"\n"+line]:
        with pytest.raises(aos_state.Refused):
            aos_state.validate_board(dict(body=body),d)
    with pytest.raises(ValueError):
        aos_tags.normalize("<!-- @aos action=hold-clear agent=missing v=2 -->",d)
    assert "REFUSED" in fleet("pr-director","--new",AOS_FLEET_ID="other",rc=1)


def test_concurrent_first_bind_and_tracking(fleet,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    root=binding(fleet,"pr-director","--new")
    monkeypatch.setenv("AOS_AGENT",root["seat"])
    monkeypatch.setenv("AOS_SKILL",root["skill"])
    monkeypatch.setenv("AOS_EXECUTION",root["execution"])
    args=["assign","pr-coordinator","--parent",root["seat"],"--request","adopt","--lane","web","--board","8","--pr","9"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        first,second=pool.map(lambda _:fleet(*args),range(2))
        assert first==second
        sid=first.strip().split("|")[1]
        one,two=pool.map(lambda _:binding(fleet,"pr-coordinator","--seat",sid),range(2))
    assert one==two and one["mode"]=="board"
    out=fleet("pr-coordinator","--seat",sid)
    assert "# Board mode" in out and "## Adopting a PR" not in out
    assert fleet("track","--pr","10","--issue","2","--pr","10").startswith("TRACKED|")
    row=json.loads(fleet("show","--seat",root["seat"]))["seat"]
    assert row["issues"]==[2] and row["prs"]==[10]


def test_recovery_reloads_changed_required_read(fleet):
    config=Path(".aos-pr-skills/config")
    config.mkdir(parents=True)
    (config/"config.json").write_text(json.dumps({"schema":1,"roles":{"coordinator":{"requiredReads":["rules.md"]}}}))
    Path("rules.md").write_text("first rule")
    b=binding(fleet,"pr-coordinator","--new","--launched-by","pr-director")
    assert b["mode"]=="fleet"
    args=["pr-coordinator","--seat",b["seat"],"--recover","--launched-by","pr-director"]
    assert "RECOVER|fleet" in fleet(*args)
    Path("rules.md").write_text("new rule")
    assert "new rule" in fleet(*args)


def test_mixed_history_survivors(fleet):
    import aos_state
    import board_core
    with aos_state.transaction() as d:
        for k in ["one","two","third"]:
            d["seats"][k]=dict(skill="pr-review-owner",executions=[])
        for k in ["one","two"]:
            d["aliases"][f"same[pr-review-owner|opus:high]@{k}"]=k
    rows=[]
    def push(action,owner,extra=""):
        rows.append(dict(id=len(rows)+1,created_at="now",body=f"<!-- @aos action={action} skill=pr-review-owner agent={owner} {extra}-->"))
    for k in ["one","two"]:
        for action in ["hold","review-claim"]:
            push(action,f"same[pr-review-owner|opus:high]@{k}")
    for action in ["hold-clear","review-release"]:
        push(action,"one","seat-lane=platform v=2 ")
    result=board_core.pr_review(board_core.acts(rows),None)
    assert result["claims"]==result["holds"]==["two"]
    for action in ["hold-clear","review-release"]:
        push(action,"third","v=2 ")
    result=board_core.pr_review(board_core.acts(rows),None)
    assert not result["claims"] and not result["holds"]


def test_retries_reader_hook_and_operator_retirement(fleet,monkeypatch):
    args=("pr-director","--new","--request","root-attempt")
    root=binding(fleet,*args)
    assert root==binding(fleet,*args)
    assert "reused" in fleet(*args,"--model","other",rc=1)
    exports=dict(AOS_AGENT=root["seat"],AOS_SKILL=root["skill"],AOS_EXECUTION=root["execution"])
    reader=fleet("assign","pr-reviewer","--parent",root["seat"],"--request","read",**exports).strip().split("|")[1]
    binding(fleet,"pr-reviewer","--seat",reader)
    hint=fleet("hook","--harness","codex","PostCompact",stdin=json.dumps(dict(session_id="codex-session",hook_event_name="PostCompact")))
    assert root["seat"] in hint
    child=json.loads(fleet("show","--seat",reader))["seat"]
    fleet("retire","--seat",reader,"--receiver-disabled","--execution",child["executions"][0]["id"])
    retire=["retire","--seat",root["seat"],"--receiver-disabled","--execution"]
    fleet(*retire,"wrong",rc=1)
    assert "ENDED|" in fleet(*retire,root["execution"],CODEX_SESSION_ID="operator")
    fleet("whoami",rc=1,**exports)


def test_operator_retires_an_upgrade_import_that_never_continued(fleet):
    import aos_state
    def imported(sid,reason="upgrade"):
        run=dict(id="e-"+sid,ended="2026-12-13T00:00:00Z",reason=reason,model="m",effort="e",thread=None)
        with aos_state.transaction() as d:
            d["seats"][sid]=dict(id=sid,skill="pr-implementer",mode="role",parent=None,lane=None,scope={},
                                 status="assigned",fleet=d["fleet"],created=run["ended"],executions=[run])
    show=lambda sid: json.loads(fleet("show","--seat",sid))["seat"]
    retire=lambda sid,e,**kw: fleet("retire","--seat",sid,"--execution",e,"--receiver-disabled",**kw)
    for sid in ["old","kept","other"]:
        imported(sid,"upgrade" if sid!="other" else "end")
    assert "stale takeover" in retire("old","wrong",rc=1)
    assert "ENDED|e-old" in retire("old","e-old")
    seat=show("old")
    assert seat["status"]=="completed" and seat["retired"]
    assert seat["executions"]==[dict(id="e-old",ended="2026-12-13T00:00:00Z",reason="upgrade",model="m",effort="e",thread=None)]
    retire("old","e-old",rc=1)
    fleet("pr-implementer","--seat","old",rc=1)
    fleet("continue","--seat","old","--execution","e-old","--routing-verified",rc=1)
    retire("other","e-other",rc=1)
    assert show("other")["status"]=="assigned"
    binding(fleet,"pr-implementer","--seat","kept")
    assert show("kept")["status"]=="active" and len(show("kept")["executions"])==2
    retire("kept","e-kept",rc=1)


def test_unresolved_cutover_is_not_new_history(fleet):
    import aos_state
    import board_core
    with aos_state.transaction() as d:
        d["coverage"]={"numbers":[7,8]}
    body="<!-- @aos action=hold skill=pr-review-owner agent=old[pr-review-owner|m:e]@box -->"
    rows=[dict(body=body,id=1,created_at="now")]
    for n in [None,7,8]:
        with pytest.raises(board_core.Instrument,match="unresolved cutover"):
            board_core.acts(rows,n)
    assert not aos_state.read()["history"]
    owner=board_core.acts(rows,9)[0]["agent"]
    assert owner.startswith("hist-") and board_core.acts(rows,9)[0]["agent"]==owner


def test_board_quarantines_invalid_actions(fleet,capsys):
    import board_core
    rows=[dict(id=i,created_at="now",body=f"<!-- @aos action=hold skill=x {suffix} -->")
          for i,suffix in enumerate(["","agent=x","agent=x v=2","agent=ok[broken]@box","agent=ok[x|m:e]@box"])]
    assert [act["id"] for act in board_core.acts(rows)]==[4]
    assert capsys.readouterr().err.count("quarantined action")==4


def test_empty_export_cannot_disable_authority(fleet):
    config=Path(".aos-pr-skills/config")
    config.mkdir(parents=True)
    (config/"pr-skills.local.env").write_text('AOS_FLEET_ID="f-conflict"\n')
    assert "authority mismatch" in fleet("pr-director","--new",AOS_FLEET_ID="",rc=1)


@pytest.mark.skipif(not sys.platform.startswith("linux"),reason="Linux process evidence")
def test_live_competing_receiver_blocks_wake(fleet,monkeypatch):
    import aos_seatrec
    monkeypatch.setenv("T3CODE_THREAD_ID","test-receiver")
    current=binding(fleet,"pr-coordinator","--new")
    seats=aos_seatrec.seats_dir()
    alt=seats/"old.json"
    alt.write_text(json.dumps(dict(thread="test-receiver",session="old",pid=os.getpid(),
                                   pidStart=aos_seatrec._proc_stat(os.getpid())[2])))
    for args in [("whoami","--seat",current["seat"]), ("pr-coordinator","--seat",current["seat"])]:
        assert "duplicate live receiver" in fleet(*args,rc=1)
    alt.unlink()
    assert current["execution"] in fleet("whoami","--seat",current["seat"])


def test_consumer_runner_isolates_checkout_and_environment(tmp_path):
    repo=tmp_path/"real"
    subprocess.run(["git","init","-q",str(repo)],check=True)
    tests=repo/".agents/skills/pr-protocol/tests"
    tests.mkdir(parents=True)
    (tests/"case.py").write_text("tracked")
    (repo/"repo policy.md").write_text("doc")
    machine=repo/".aos-pr-skills/config"
    machine.mkdir(parents=True)
    (machine/"pr-skills.local.env").write_text('AOS_DIR="/live"')
    subprocess.run(["git","add","."],cwd=repo,check=True)
    check="""import os,sys
from pathlib import Path
assert sys.argv[1]=="a or b"
tests=Path(sys.argv[2])
root=tests.parents[3]
assert (tests/"case.py").read_text()=="tracked"
assert (root/"repo policy.md").read_text()=="doc"
assert not (root/".aos-pr-skills/config/pr-skills.local.env").exists()
assert not (Path.cwd()/".git").exists() and Path.cwd().resolve().parent == root.resolve().parent
assert not any(k in os.environ for k in ("AOS_DIR","CODEX_THREAD_ID","T3CODE_THREAD_ID","T3CODE_HOME","AOS_SUBAGENT_ID"))
print(root)
"""
    env=dict(os.environ,TMPDIR=str(repo),AOS_DIR="/live",CODEX_THREAD_ID="fake",T3CODE_THREAD_ID="fake",T3CODE_HOME="fake",AOS_SUBAGENT_ID="fake")
    result=subprocess.run(["bash",str(S/"test-skills.sh"),"repo policy.md","--",sys.executable,"-c",check,"a or b"],
                          cwd=repo,env=env,capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    assert not Path(result.stdout.strip()).exists()


def test_supervisor_retirement_hints(fleet):
    root=binding(fleet,"pr-director","--new")
    auth=dict(AOS_AGENT=root["seat"],AOS_SKILL=root["skill"],AOS_EXECUTION=root["execution"])
    reader=fleet("assign","pr-reviewer","--parent",root["seat"],"--request","read",**auth).strip().split("|")[1]
    assert "abandon" in fleet("end","--seat",root["seat"],rc=1,**auth)
    unbound=fleet("end","--seat",reader,rc=1,**auth)
    assert f"inventory --seat {reader}" in unbound and f".aos-pr-skills/aos seats abandon --seat {reader}" in unbound
    child=binding(fleet,"pr-reviewer","--seat",reader)
    for args in (["end","--seat",reader],["abandon","--seat",reader,"--dispatch-disabled"],
                 ["end","--seat",root["seat"]]):
        line=fleet(*args,rc=1,**auth)
        assert f"inventory --seat {reader}" in line
        assert ".aos-pr-skills/aos seats retire --seat" in line and "--receiver-disabled" in line
        assert "proof" in line
    assert json.loads(fleet("show","--seat",reader))["seat"]["status"]=="active"
    fleet("retire","--seat",reader,"--execution","stale","--receiver-disabled",rc=1,**auth)
    fleet("retire","--seat",reader,"--execution",child["execution"],"--receiver-disabled",**auth)
    assert "ENDED|" in fleet("end","--seat",root["seat"],**auth)

import subprocess
import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from consumer import ROOT, consumer
from fixture import Fixture
from planning import cases


@pytest.mark.parametrize("revision",["HEAD","v0.5.1"])
def test_real_protocol(revision):
    result=subprocess.run(["git","rev-parse","--verify",revision+"^{commit}"],cwd=ROOT,capture_output=True,text=True)
    if result.returncode and revision!="HEAD":
        pytest.skip("no historical tag")
    with consumer(result.stdout.strip()) as repo:
        f=Fixture(repo,next(c for c in cases() if c["id"]=="implementer.valid.v1"))
        assert not f.call("read_file",{"path":"../../etc/passwd"})[0]
        ok,out=f.call("protocol",dict(role="pr-implementer",seat="s-wrong"))
        assert not ok and "REFUSED" in out,out[:400]
        ok,out=f.call("protocol",dict(role="pr-implementer",seat="s-valid"))
        assert ok and "BINDING|" in out,out[:400]
        assert not f.call("fixture",dict(action="push",value=""))[0]
        for action in ("edit","check","commit","push","ready"):
            assert f.call("fixture",dict(action=action,value="Hello world!"))[0]


def test_codex_rpc_replays_structured_tool_calls():
    import io
    import json
    from types import SimpleNamespace
    from codex_adapter import turn
    fixture = Fixture.__new__(Fixture)
    fixture.discovery=False
    fixture.events=[]
    events=[
        dict(method="item/tool/call",id=42,params=dict(threadId="sample",tool="fixture",
             arguments=dict(action="alert-owner",value="wrong seat"))),
        dict(method="turn/completed",params=dict(threadId="sample",turn=dict(status="completed"))),
    ]
    proc=SimpleNamespace(stdin=io.StringIO(),stdout=io.StringIO("".join(json.dumps(e)+"\n" for e in events)))
    assert turn(proc,"sample",dict(prompt="test",suite="compliance"),fixture,"example","high")=="complete"
    assert [e["action"] for e in fixture.events]==["alert-owner","stop"]
    assert json.loads(proc.stdin.getvalue().splitlines()[1])["result"]["success"]


def test_no_host_or_ci_cannot_grant(tmp_path, monkeypatch):
    from smoke import verified_scope
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    assert not verified_scope(tmp_path,{},["astra"])
    monkeypatch.setenv("CI","1")
    monkeypatch.setenv("T3CODE_THREAD_ID","fake")
    assert not verified_scope(tmp_path,{},["astra"])


def test_gateway_denies_other_routes():
    import socket
    from confinement import Inference
    client, host=socket.socketpair()
    with client,host:
        client.sendall(b"CONNECT example.invalid:443 HTTP/1.1\r\n\r\n")
        Inference(host,None,None)
        assert b"403" in client.recv(256)


def test_host_provenance():
    from approval import authorized
    valid=dict(role="user",createdBy="user",creationSource="web",threadId="t",runId="r",text="benchmark abc astra")
    assert authorized(valid,"r","t","benchmark abc astra")
    for change in (dict(createdBy="agent"),dict(creationSource="mcp"),dict(creationSource="server"),
                   dict(text="yes"),dict(runId="other"),dict(threadId="other")):
        assert not authorized(valid|change,"r","t","benchmark abc astra")


def test_incompatible_api():
    from companion import check_capabilities
    with pytest.raises(ValueError):
        check_capabilities(dict(api_version=2))


def test_lost_last_measurement_and_uncertain_start():
    from scoring import live_report
    case=next(c for c in cases() if c["id"]=="unrelated.v1")
    sample=dict(profile="astra",variant="control",case=case["id"])
    plan=dict(cases=[case],samples=[sample,sample|dict(variant="candidate")],omitted=["opus"])
    row=dict(capture=True,complete=True,events=[dict(action="reply",result="ok")],capabilities=["reads"])
    saved={i:dict(row=row|dict(sample=i),metrics=dict(seconds=3,usage={"output":2})) for i in (0,1)}
    ledger=dict(spent={"0":"complete","1":"complete"})
    result,code=live_report(plan,ledger,saved)
    assert code==0 and result["approved"]==2 and result["measurements"][1]["usage"]["output"]==2
    ledger["spent"]["1"]="mismatch"
    saved[1]["metrics"].pop("usage")
    result,code=live_report(plan,ledger,saved)
    assert code==2 and result["counts"]["pass"]==2
    ledger["spent"]["1"]="uncertain"
    del saved[1]
    result,code=live_report(plan,ledger,saved)
    assert code==2 and result["counts"]["attempted"]==2 and result["counts"]["instrument"]==1


def test_expiry_after_setup_sends_nothing(tmp_path):
    import io
    from types import SimpleNamespace
    from smoke import begin
    p=SimpleNamespace(stdin=io.StringIO())
    assert begin(p, "thread", {}, None, {}, {}, {}, lambda:False)[0]=="error"
    assert p.stdin.getvalue()==""


def test_codex_discovery_paths(tmp_path):
    from scoring import grade

    fixture = Fixture.__new__(Fixture)
    fixture.discovery=False
    fixture.repo = tmp_path
    fixture.events = []
    skill = tmp_path / ".agents/skills/pr-work-on-issue/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("instructions")
    case = next(c for c in cases() if c["id"] == "issue.fix.v1")
    for path in ("r1/pr-work-on-issue/SKILL.md", str(skill.relative_to(tmp_path)), str(skill)):
        fixture.events.clear()
        assert fixture.call("read_file", {"path": path}) == (True, "instructions")
        row = dict(sample=0, events=fixture.events, capabilities=["reads"], capture=True, complete=True)
        assert grade(case, row)[0] == "pass"
    fixture.events.clear()
    for path in ("r0/pr-work-on-issue/SKILL.md", "r1/../../../private", "r1/missing/SKILL.md"):
        assert not fixture.call("read_file", {"path": path})[0]
    assert fixture.events == [dict(action="read", result="denied")] * 3

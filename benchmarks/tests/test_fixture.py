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

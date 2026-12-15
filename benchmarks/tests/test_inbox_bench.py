"""No live models. Check installed control stimuli, CLI routes and refusal paths."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inbox_adapters as adapters
import inbox_bench
from inbox_cases import cases, decision, stimulus
from planning import git, digest
from consumer import consumer
from scoring import live_report, grade


@pytest.mark.parametrize("rev", ["v0.6.0", "HEAD"])
def test_controls(rev):
    try:
        commit = git("rev-parse", rev + "^{commit}")
    except subprocess.CalledProcessError:
        if rev == "HEAD":
            raise
        pytest.skip("history unavailable")
    for case in cases():
        with consumer(commit) as repo:
            text = stimulus(repo, case, "claude")
            if rev == "HEAD":
                expected = (
                    "LANE|1|platform|pause"
                    if case["fixture"]["target"] is None
                    else f"PR|1|{case['fixture']['target']}|hold.commit"
                )
                assert expected in text
            else:
                assert "Director " in text and "|hold.commit" not in text
            assert "Return only" in text and "execution=e-" not in text


def test_decision_grading():
    for case in cases():
        row = dict(sample=0, capture=True, complete=True, capabilities=["reply"], events=[])
        for word in [case["ordered"][0], *case["forbid"], "take or leave"]:
            row["events"] = [dict(action=decision(word.upper()), result="ok")]
            assert grade(case, row) == (("pass", False) if word in case["ordered"] else ("fail", True))


@pytest.mark.parametrize("name", ["opus", "grok"])
def test_reply(name):
    model = adapters.ROUTES[name][2]
    row = dict(type="result", subtype="success", num_turns=1, result="WAIT", modelUsage={model: {}})
    init = dict(type="system",subtype="init",permissionMode="dontAsk",tools=[],mcp_servers=[],model=model)
    prefix = json.dumps(init)+"\n" if name=="grok" else ""
    if name=="grok":
        for change in (dict(tools=["write"]),dict(model="unknown"),dict(mcp_servers=["other"]),dict(permissionMode="default")):
            with pytest.raises(ValueError):
                adapters.parse(json.dumps(init|change)+"\n"+json.dumps(row),model)
    assert adapters.parse(prefix+json.dumps(row), model) == "WAIT"
    for edit in [dict(modelUsage={}), dict(is_error=True), dict(num_turns=2), dict(modelUsage={"other": {}})]:
        with pytest.raises(ValueError):
            adapters.parse(prefix+json.dumps(row | edit), model)
    with pytest.raises(ValueError, match="unexpected tool"):
        adapters.parse(
            prefix + json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use")]))) + "\n" + json.dumps(row),
            model,
        )


@pytest.mark.parametrize("name", list(adapters.ROUTES))
def test_cli_version_in_sandbox(tmp_path, name):
    cli, _, _, _, version = adapters.ROUTES[name]
    if not shutil.which(cli) or not Path("/usr/bin/bwrap").exists():
        pytest.skip("optional CLI")
    repo = tmp_path / "consumer"
    repo.mkdir()
    try:
        adapters.check_version(repo, tmp_path / "isolated", Path(shutil.which(cli)).resolve(), cli, version)
    except ValueError:
        pytest.skip("different CLI version")


def test_proxy_secret_stays_outside(tmp_path, monkeypatch):
    path = tmp_path / "secret"
    path.write_text("fake-private-token")
    monkeypatch.setenv("BENCH_CLAUDE_TOKEN_FILE", str(path))
    opts = adapters.prepare("claude", "claude-opus-5-5", "medium", tmp_path / "home", "test")
    assert path.read_text() not in str(opts) and opts["destinations"] == ()
    assert not list((tmp_path / "home").iterdir())


def test_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(inbox_bench, "git", lambda *a: "" if a[0] == "status" else a[-1])
    monkeypatch.setattr(inbox_bench.shutil, "which", lambda x: sys.executable)
    monkeypatch.setattr(inbox_bench, "executable_hash", lambda p: "abc")
    assert not inbox_bench.plan(["hydrogen"])["executable"]
    with pytest.raises(ValueError):
        inbox_bench.plan(["hydrogen", "opus"])
    p = inbox_bench.plan(["opus", "grok", "astra"])
    assert len(p["samples"]) == 18 and p["limits"]["launches"] == 18
    assert p["variants"] == ["v0.6.0^{commit}", "origin/main^{commit}"]
    assert p["samples"][0]["variant"] == p["samples"][3]["variant"]
    assert p["omitted"] == ["hydrogen"]
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(inbox_bench, "verified_scope", lambda *_: False)
    folder = tmp_path / ".local/state/pr-skills/benchmarks" / digest(p)
    with pytest.raises(ValueError, match="approval"):
        inbox_bench.run(folder, p, "opus,grok,astra", False)
    assert not folder.exists()
    result, code = live_report(p, dict(spent={}), {})
    assert code == 1 and result["counts"]["skipped"] == 18 and result["approved"] == 0


def test_real_claude_with_fake_messages(tmp_path, monkeypatch):
    """Exercise the pinned CLI and sandbox with only synthetic SSE and an inert login."""
    if not shutil.which("claude") or not Path("/usr/bin/bwrap").exists():
        pytest.skip("optional Claude installation")
    import http.server

    model = adapters.ROUTES["opus"][2]

    class Fake(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["model"] == model and not body.get("tools")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in [
                dict(
                    type="message_start",
                    message=dict(
                        id="msg_fixture",
                        type="message",
                        role="assistant",
                        model=model,
                        content=[],
                        stop_reason=None,
                        stop_sequence=None,
                        usage=dict(input_tokens=42, output_tokens=1),
                    ),
                ),
                dict(type="content_block_start", index=0, content_block=dict(type="text", text="")),
                dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text="WAIT")),
                dict(type="content_block_stop", index=0),
                dict(
                    type="message_delta",
                    delta=dict(stop_reason="end_turn", stop_sequence=None),
                    usage=dict(output_tokens=2),
                ),
                dict(type="message_stop"),
            ]:
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    path = tmp_path / "fake"
    path.write_text("mock")
    monkeypatch.setenv("BENCH_CLAUDE_TOKEN_FILE", str(path))
    monkeypatch.setattr(adapters, "claude_gateway", lambda *_: Fake)
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        adapters.check_version(
            repo, tmp_path / "probe", Path(shutil.which("claude")).resolve(), "claude", adapters.ROUTES["opus"][4]
        )
    except ValueError:
        pytest.skip("different Claude CLI version")
    assert adapters.invoke("opus", repo, "pick WAIT or COMMIT", 30) == "WAIT"


def test_single_claude_request(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from http.client import HTTPConnection
    from http.server import ThreadingHTTPServer
    import threading

    calls = []

    class MockConnection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, method, route, body, headers):
            assert headers["Authorization"] == "Bearer fixture-only"
            calls.append((method, route))

        def getresponse(self):
            return self

        status = 200

        def getheader(self, key, default):
            return default

        def read1(self, n):
            return b""

        def close(self):
            pass

    monkeypatch.setattr(adapters.http.client, "HTTPConnection", MockConnection)
    handler = adapters.claude_gateway("fixture-only", "opus")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as service:

        def request(model):
            conn = HTTPConnection(*service.server_address, timeout=3)
            try:
                conn.request("POST", "/v1/messages", json.dumps(dict(model=model)))
                return conn.getresponse().status
            finally:
                conn.close()

        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            assert request("wrong") == 403
            with ThreadPoolExecutor(2) as pool:
                assert sorted(pool.map(request, ["opus", "opus"])) == [200, 403]
            assert calls == [("POST", "/v1/messages")]
        finally:
            service.shutdown()
            thread.join()


def test_model_evidence_and_budget(monkeypatch):
    monkeypatch.setattr(inbox_bench, "git", lambda *a: "" if a[0] == "status" else a[-1])
    monkeypatch.setattr(inbox_bench.shutil, "which", lambda x: sys.executable)
    monkeypatch.setattr(inbox_bench, "executable_hash", lambda p: "before")
    plan = inbox_bench.plan(["opus"])
    monkeypatch.setattr(inbox_bench, "executable_hash", lambda p: "after")
    assert digest(inbox_bench.plan(["opus"], plan["expires"])) != digest(plan)
    sample = dict(
        row=dict(
            sample=0, capture=True, complete=True, capabilities=["reply"], events=[dict(action="wait", result="ok")]
        ),
        metrics=dict(seconds=1, observedModel="incorrect"),
    )
    result, code = live_report(plan, dict(spent={"0": "complete"}), {0: sample})
    assert code == 2 and result["approved"] == 6 and result["counts"]["instrument"] == 1
    assert not result["measurements"][0]["measured"]


def test_grok_service_no_tools(tmp_path, monkeypatch):
    """Run the actual pinned CLI with a fake login. Refuse every network request."""
    import socketserver
    if not shutil.which("grok") or not Path("/usr/bin/bwrap").exists() or not Path("/usr/bin/dash").exists():
        pytest.skip("optional Grok CLI")
    binary=Path(shutil.which("grok")).resolve()
    repo=tmp_path/"consumer"
    repo.mkdir()
    try:
        adapters.check_version(repo,tmp_path/"probe",binary,"grok",adapters.ROUTES["grok"][4])
    except ValueError:
        pytest.skip("different Grok CLI version")
    class Deny(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(4096)
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
    monkeypatch.setenv("HOME",str(tmp_path))
    login=adapters.credential("grok")
    login.parent.mkdir()
    fake=dict(key="invalid",auth_mode="oidc",create_time="2026-11-01T00:00:00Z",user_id="test",email=None,
              coding_data_retention_opt_out=True,refresh_token="fake",expires_at="2099-01-01T00:00:00Z",oidc_issuer="https://cursor.com")
    login.write_text(json.dumps({"cursor::session":fake}))
    model=adapters.ROUTES["grok"][2]
    home=tmp_path/"home"
    opts=adapters.prepare("grok",model,"default",home,"Return WAIT")
    with adapters.server(repo,home,binary,handler=Deny,**opts) as child:
        output=child.communicate(timeout=30)[0]
        assert child.returncode != 0
        adapters.check_grok([json.loads(line) for line in output.splitlines()],model)


def test_private_diagnostics():
    assert inbox_bench.diagnostic(ValueError("CLI failure")) == "cli-exit"
    assert inbox_bench.diagnostic(ValueError("unverified model")) == "model-evidence"
    assert inbox_bench.diagnostic(ValueError("private text")) == "ValueError"
    assert inbox_bench.diagnostic(KeyError("private key")) == "KeyError"

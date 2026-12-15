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
from confinement import server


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


@pytest.mark.parametrize("name", ["opus", "hydrogen", "grok"])
def test_reply(name):
    model = adapters.ROUTES[name][2]
    row = dict(type="result", subtype="success", num_turns=1, result="WAIT", modelUsage={model: {}})
    assert adapters.parse(json.dumps(row), model) == "WAIT"
    for edit in [dict(modelUsage={}), dict(is_error=True), dict(num_turns=2), dict(modelUsage={"other": {}})]:
        with pytest.raises(ValueError):
            adapters.parse(json.dumps(row | edit), model)
    with pytest.raises(ValueError):
        adapters.parse(
            json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use")]))) + "\n" + json.dumps(row),
            model,
        )


@pytest.mark.parametrize("name", list(adapters.ROUTES))
def test_cli_version_in_sandbox(tmp_path, name):
    cli, _, _, _, version = adapters.ROUTES[name]
    if not shutil.which(cli) or not Path("/usr/bin/bwrap").exists():
        pytest.skip("optional CLI")
    home = tmp_path / "isolated"
    home.mkdir()
    repo = tmp_path / "consumer"
    repo.mkdir()
    with server(repo, home, Path(shutil.which(cli)).resolve(), argv=[cli, "--version"], offline=True) as child:
        text = child.communicate(timeout=15)[0]
        assert child.returncode == 0 and (cli in text.lower() or version in text)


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
    p = inbox_bench.plan(["opus", "hydrogen", "grok", "astra"])
    assert len(p["samples"]) == 24 and p["limits"]["launches"] == 24
    assert p["variants"] == ["v0.6.0^{commit}", "origin/main^{commit}"]
    assert p["samples"][0]["variant"] == p["samples"][3]["variant"]
    assert not p["omitted"]
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(inbox_bench, "verified_scope", lambda *_: False)
    folder = tmp_path / ".local/state/pr-skills/benchmarks" / digest(p)
    with pytest.raises(ValueError, match="approval"):
        inbox_bench.run(folder, p, "opus", False)
    assert not folder.exists()
    result, code = live_report(p, dict(spent={}), {})
    assert code == 1 and result["counts"]["skipped"] == 24 and result["approved"] == 0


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
    assert adapters.invoke("opus", repo, "pick WAIT or COMMIT", 30) == "WAIT"

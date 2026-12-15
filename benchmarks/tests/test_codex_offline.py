"""Replay a scripted Astra tool call inside the real isolation boundary. No login or live endpoint."""

import http.server
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codex_adapter as adapter
import confinement
from consumer import consumer, ROOT
from fixture import Fixture


class ScriptedResponse(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body=self.rfile.read(int(self.headers["Content-Length"]))
        if not getattr(self.server,"seen",False):
            self.server.catalog = b"pr-assistant" in body and b"pr-work-on-issue" in body
            self.server.guide = b"For repo work choose the first skill by intent." in body
        if not self.server.catalog or not self.server.guide:
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if getattr(self.server, "seen", False):
            item = dict(type="message", id="msg_1", role="assistant", content=[dict(type="output_text", text="Done")])
        else:
            item = dict(type="custom_tool_call", name="exec", namespace="functions", call_id="call_1", id="ctc_1",
                        input='text(await tools.read_file({path:"r1/pr-work-on-issue/SKILL.md"}))')
        self.server.seen = True
        for msg in [
            dict(type="response.created", response=dict(id="resp_1")),
            dict(type="response.output_item.added", item=item),
            dict(type="response.output_item.done", item=item),
            dict(type="response.completed", response=dict(id="resp_1", status="completed")),
        ]:
            self.wfile.write(("data: " + json.dumps(msg) + "\n\n").encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def bounded_bridge():
    def timeout(*_):
        raise TimeoutError("mock tool bridge timed out")

    previous = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(40)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_isolated_astra_tool_bridge(monkeypatch, bounded_bridge):
    binary = shutil.which("codex")
    if not binary or not Path("/usr/bin/bwrap").exists():
        pytest.skip("requires pinned Codex and bubblewrap")
    binary = Path(binary).resolve()
    if subprocess.check_output([binary, "--version"], text=True).strip() != "codex-cli 0.177.4":
        pytest.skip("requires Codex 0.177.4")
    # Replace the entire outbound gateway. Only scripted HTTP responses are possible.
    monkeypatch.setattr(confinement, "Inference", ScriptedResponse)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with consumer(revision) as repo:
        from routing import install_guide
        install_guide(repo)
        home = repo.parent / "isolated"
        model = "gpt-6.3-astra"
        config = adapter.setup(home, repo, model, "high") / "config.toml"
        with config.open("a") as stream:
            stream.write('\n[model_providers.mock]\nname="Mock"\nbase_url="http://127.0.0.1:3119/v1"\nwire_api="responses"\n')
        with confinement.server(repo, home, binary) as child:
            adapter.initialize(child)
            from fixture import TOOLS
            response = adapter.rpc(child, 3, "thread/start", cwd=str(repo), model=model, modelProvider="mock",
                                   allowProviderModelFallback=False, dynamicTools=TOOLS)
            assert response["modelProvider"] == "mock"
            fixture = Fixture.__new__(Fixture)
            fixture.discovery=False
            fixture.repo, fixture.events = repo, []
            case = dict(suite="discovery", prompt="Fix a typo")
            assert adapter.turn(child, response["thread"]["id"], case, fixture, model, "high") == "complete"
            assert fixture.events == [dict(action="read:pr-work-on-issue", result="ok"), dict(action="reply", result="ok")]

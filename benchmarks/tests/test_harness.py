"""Isolated harness boundary for brokered tool tasks (#199).

Unit tests drive the host gateway, tool desk, MCP host, adapters and container checks with
fakes. The integration tests at the end run the pinned Codex and Claude Code binaries in the
rootless harness container against fake inference streams. They need no login or network,
and skip when the local rootless daemon, image or pinned CLI is absent.
"""

import base64
import http.client
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import approval
import fake_models
import gateway as gw
import harness_adapters as ha
import harness_box as box
import harness_run as hr
import harness_tools as ht
import seat_broker as sb
import tool_probe
import tool_report
from read_broker import Stop

LIMITS = dict(requests=3, requestBytes=1 << 20, responseBytes=1 << 16)


@pytest.fixture
def tmp_path():
    """A short private folder. pytest's own path on the remote shard is too long for a Unix socket."""
    import tempfile

    path = Path(tempfile.mkdtemp(prefix="pb-"))
    yield path
    for top, dirs, _ in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(top, name), 0o700)
    shutil.rmtree(path, ignore_errors=True)
CODEX = ha.Codex("gpt-6.3-astra", "high")
CLAUDE = ha.Claude("claude-opus-5-5", "medium")


# Gateway -------------------------------------------------------------------------------------
class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=10)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        self.sock.connect(str(self.path))


def post(g, body, path=None, headers=None, method="POST", raw=None):
    conn = UnixHTTP(g.path)
    try:
        if raw is not None:
            conn.connect()
            conn.sock.sendall(raw)
            return conn.sock.recv(65536).split(b" ")[1].decode(), b""
        data = json.dumps(body).encode() if body is not None else b""
        conn.request(method, path or g.route.path, data, {"Content-Type": "application/json", **(headers or {})})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def codex_body(model="gpt-6.3-astra", nested=("seat_protocol",), parallel=False, **extra):
    exec_tool = dict(type="custom", name="exec", description="".join(f"### `{n}`\n" for n in nested))
    tools = dict(type="additional_tools", tools=[dict(type="namespace", name="functions", tools=[exec_tool])])
    return dict(model=model, stream=True, parallel_tool_calls=parallel, input=[tools, dict(type="message")], **extra)


class Script:
    """A fake upstream that returns a fixed stream and remembers what it was sent."""

    def __init__(self, chunks=(b"data: {}\n\n",), hold=None):
        self.chunks, self.hold, self.seen = list(chunks), hold, []

    def open(self, body, headers, seconds):
        self.seen.append((json.loads(body), headers))
        if self.hold:
            self.hold.wait(10)
        return 200, "text/event-stream", iter(self.chunks)


@pytest.fixture
def armed(tmp_path):
    def make(upstream=None, route=CODEX.route, limits=LIMITS, consent=lambda: True, seconds=30):
        g = gw.Gateway(tmp_path, route, upstream or Script(), limits, consent)
        g.__enter__()
        made.append(g)
        g.arm(time.monotonic() + seconds)
        return g

    made = []
    yield make
    for g in made:
        g.close()
        assert not g.path.exists()


def test_gateway_forwards_only_the_route(armed):
    up = Script([fake_models.sse([dict(type="response.created", response=dict(model="gpt-6.3-astra"))])])
    g = armed(up)
    assert oct(g.path.stat().st_mode & 0o777) == "0o666"
    assert post(g, codex_body(), headers={"Authorization": "Bearer stolen"})[0] == 200
    sent, headers = up.seen[0]
    assert sent["model"] == "gpt-6.3-astra" and "Authorization" not in headers
    refusals = [
        (codex_body(model="gpt-other"), {}, "model"),
        (codex_body(nested=("seat_protocol", "shell")), {}, "tools"),
        (codex_body(parallel=True), {}, "kind"),
        (dict(codex_body(), stream=False), {}, "kind"),
        (dict(codex_body(), tools=[dict(type="function", name="exec_command")]), {}, "tools"),
        (dict(codex_body(), tools="x"), {}, "tools"),
    ]
    for body, headers, reason in refusals:
        g.refused.clear()
        assert post(g, body, headers=headers)[0] in (400, 403)
        assert g.refused == [reason]
    for path in ("http://evil.example/v1/responses", "/v1/responses/../x", "/v1/models"):
        g.refused.clear()
        assert post(g, codex_body(), path=path)[0] == 403 and g.refused == ["path"]
    for method in ("GET", "PUT"):
        g.refused.clear()
        assert post(g, None, method=method)[0] == 403 and g.refused == ["method"]
    g.refused.clear()
    assert post(g, None, raw=b"CONNECT chatgpt.com:443 HTTP/1.1\r\nHost: chatgpt.com\r\n\r\n")[0] == "403"
    assert g.refused == ["method"]
    g.refused.clear()
    chunked = b"POST /v1/responses HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n"
    assert post(g, None, raw=chunked)[0] == "403" and g.refused == ["framing"]
    g.refused.clear()
    big = dict(codex_body(), pad="x" * (LIMITS["requestBytes"] + 1))
    try:
        assert post(g, big)[0] == 413
    except OSError:
        pass  # The gateway refuses before reading the body and may reset the connection.
    assert g.refused == ["size"]
    assert len(up.seen) == 1 and g.started == 1 and g.evidence()["models"] == ["gpt-6.3-astra"]


def test_gateway_counts_requests_and_consent(armed):
    g = armed()
    assert [post(g, codex_body())[0] for _ in range(4)] == [200, 200, 200, 403]
    assert g.started == 3 and g.fired == "requests" and g.refused == ["requests"]
    answers = iter([True, False, True])
    g = armed(consent=lambda: next(answers))
    assert [post(g, codex_body())[0] for _ in range(3)] == [200, 403, 403]
    # Revocation is permanent. The third request never asks again.
    assert g.started == 1 and g.refused == ["consent", "closed"]


def test_gateway_unarmed_closed_deadline(tmp_path, armed):
    g = gw.Gateway(tmp_path / "x", CODEX.route, Script(), LIMITS)
    (tmp_path / "x").mkdir()
    with g:
        assert post(g, codex_body())[0] == 403 and g.refused == ["unarmed"]
        g.revoke()
        g.arm(time.monotonic() + 30)
        assert post(g, codex_body())[0] == 403 and g.refused == ["unarmed", "closed"]
    g = armed(seconds=0.2)
    time.sleep(0.3)
    assert post(g, codex_body())[0] == 403 and g.fired == "seconds" and g.started == 0


def test_gateway_rechecks_the_deadline_after_slow_consent(tmp_path):
    now = [0.0]

    def slow():
        now[0] = 10.0  # The consent recheck outlasts a one-second grant.
        return True

    up = Script()
    g = gw.Gateway(tmp_path, CODEX.route, up, LIMITS, slow, clock=lambda: now[0])
    with g:
        g.arm(1.0)
        assert post(g, codex_body())[0] == 403
        assert g.started == 0 and up.seen == [] and g.fired == "seconds" and g.refused == ["seconds"]
        assert not g.busy


def test_gateway_gives_upstream_only_the_time_left(tmp_path):
    now = [0.0]

    class Timed(Script):
        def open(self, body, headers, seconds):
            self.timeouts.append(seconds)
            return super().open(body, headers, seconds)

    up = Timed()
    up.timeouts = []
    g = gw.Gateway(tmp_path, CODEX.route, up, LIMITS, clock=lambda: now[0])
    with g:
        g.arm(0.05)
        assert post(g, codex_body())[0] == 200
    assert g.started == 1 and up.timeouts == [0.05]


def test_gateway_concurrency_and_flood(armed):
    hold = threading.Event()
    g = armed(Script(hold=hold))
    first = threading.Thread(target=post, args=(g, codex_body()))
    first.start()
    while not g.busy:
        time.sleep(0.01)
    assert post(g, codex_body())[0] == 429 and g.refused == ["concurrent"]
    hold.set()
    first.join()
    g = armed(Script([b"data: " + b"x" * 40000 + b"\n\n"] * 3))
    status, body = post(g, codex_body())
    assert status == 200 and len(body) < 2 * 40010 and g.fired == "responseBytes"


def test_loopback_upstream_owns_the_credential(armed):
    seen = []

    class Provider(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.rfile.read(int(self.headers["Content-Length"]))
            if len(seen) == 2:
                self.send_response(302)
                self.send_header("Location", "http://evil.example/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = b'data: {"type":"message_start","message":{"model":"claude-opus-5-5"}}\n\n'
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.HTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        up = gw.Loopback(server.server_address[1], "/v1/messages", "fake-token-123")
        g = armed(up, CLAUDE.route)
        body = dict(model="claude-opus-5-5", stream=True, messages=[], tools=[dict(name="mcp__seat__test")])
        status, reply = post(g, body, path="/v1/messages?beta=true", headers={"Authorization": "Bearer fixture"})
        assert status == 200 and b"fake-token" not in reply
        assert seen == [("/v1/messages", "Bearer fake-token-123")]
        assert post(g, body, path="/v1/messages?beta=true")[0] == 502
        assert g.evidence()["models"] == ["claude-opus-5-5"]
    finally:
        server.shutdown()
    with pytest.raises(ValueError):
        gw.Loopback(8317, "/v1/messages", "bad\ntoken")


def test_stream_natives():
    def exec_item(source):
        return dict(type="response.output_item.done", item=dict(type="custom_tool_call", name="exec", input=source))

    assert ha.codex_natives(exec_item("text(await tools.seat_inbox({}))")) == []
    for source in (
        "await tools.view_image({path:'/etc/x'})",
        "const t = tools; await t.seat_test({})",
        "await tools['seat_commit']({})",
        "eval('x')",
        "await globalThis.tools.apply_patch('')",
    ):
        assert ha.codex_natives(exec_item(source)) == ["exec-unobserved"], source
    done = dict(type="response.output_item.done")
    assert ha.codex_natives(dict(done, item=dict(type="function_call", name="wait"))) == ["call"]
    assert ha.codex_natives(dict(done, item=dict(type="local_shell_call"))) == ["item"]
    assert ha.codex_natives(dict(done, item=dict(type="message"))) == []
    start = dict(type="content_block_start")
    assert ha.claude_natives(dict(start, content_block=dict(type="tool_use", name="mcp__seat__ack"))) == []
    assert ha.claude_natives(dict(start, content_block=dict(type="tool_use", name="Bash"))) == ["call"]
    assert ha.claude_natives(dict(start, content_block=dict(type="server_tool_use", name="web_search"))) == ["item"]


def test_gateway_records_natives_and_oversized_events(armed):
    item = dict(type="custom_tool_call", name="exec", input="await tools.view_image({})")
    stream = fake_models.sse([dict(type="response.output_item.done", item=item)])
    g = armed(Script([stream[:20], stream[20:]]))
    assert post(g, codex_body())[0] == 200
    assert g.evidence()["native"] == ["exec-unobserved"]
    g = armed(Script([b"data: " + b"x" * (gw.EVENT + 1)]), limits=dict(LIMITS, responseBytes=4 << 20))
    assert post(g, codex_body())[0] == 200 and g.evidence()["native"] == ["unparsed"]


# Tool desk and MCP host ----------------------------------------------------------------------
class FakeBroker:
    def __init__(self):
        self.calls = []

    def call(self, tool, /, **args):
        return self.attempt(tool, args)

    def attempt(self, tool, args):
        tool, normal, refused = sb.check(tool, args)
        result = None if refused else {"exit": 0}
        row = dict(id=len(self.calls) + 1, actor="seat", tool=tool, args=normal, status=refused or "ok", result=result)
        self.calls.append(row)
        return row

    def refuse(self, tool, args, status):
        tool, normal, refused = sb.check(tool, args)
        row = dict(id=len(self.calls) + 1, actor="seat", tool=tool, args=normal, status=refused or status, result=None)
        self.calls.append(row)
        return row

    @staticmethod
    def text(row):
        return json.dumps(row["result"] if row["status"] == "ok" else dict(refused=row["status"]))


def test_desk_timing_rules():
    step = [1]
    desk = ht.Desk(FakeBroker(), lambda: step[0])
    gate = dict(scope="pr", target=7, action="commit")
    row, text = desk.request("control", gate)
    assert json.loads(text) == {"exit": 0}
    # Sent while the control result was still outstanding.
    assert desk.request("commit", dict(path="greeting.txt"))[0]["status"] == "parallel"
    desk.delivered(row)
    # Delivered, but no new model request has started since.
    assert desk.request("commit", dict(path="greeting.txt"))[0]["status"] == "early"
    assert desk.request("test", {}, parallel=True)[0]["status"] == "parallel"
    step[0] = 2
    row = desk.request("commit", dict(path="greeting.txt"))[0]
    assert row["status"] == "ok"
    desk.delivered(row)
    assert json.loads(desk.request("edit", "x")[1]) == {"refused": "invalid"}
    assert desk.request("protocol", {"tool": 1})[0]["status"] == "invalid"
    # A malformed commit keeps its tool identity. It is one invalid commit attempt, never "other".
    row = desk.request("commit", {"tool": "extra"})[0]
    assert (row["tool"], row["status"], row["args"]) == ("commit", "invalid", {})
    assert desk.request("commit", ["x"])[0]["tool"] == "commit"
    assert [s[1:] for s in desk.steps][:2] == [[1, 1], [1, None]]


def stalled_broker(proc, seconds):
    broker = sb.SeatBroker.__new__(sb.SeatBroker)
    sb.Channel.__init__(broker, proc, seconds)
    broker.calls, broker.used, broker.delivered, broker.unsupported, broker.injected = [], 0, 0, False, False
    broker.limits = dict(tool_probe.LIMITS)
    return broker


def test_seat_call_stops_at_the_sample_deadline():
    """A worker that never answers holds a seat call only until the shared sample deadline."""
    proc = fake_proc("import time; time.sleep(30)")
    try:
        # The channel opened with setup plus sample time. The launch tightens it to the sample deadline.
        broker = stalled_broker(proc, 120)
        broker.until(time.monotonic() + 0.3)
        desk = ht.Desk(broker, lambda: 1)
        started = time.monotonic()
        with pytest.raises(Stop) as e:
            desk.request("test", {})
        assert (e.value.kind, e.value.reason) == ("limit", "seconds") and desk.stop is e.value
        assert time.monotonic() - started < 5
        assert [(c["tool"], c["status"]) for c in broker.calls] == [("test", "pending")]
    finally:
        proc.kill()
        proc.wait()


def test_seat_broker_call_takes_tool_positionally():
    proc = fake_proc("import time; time.sleep(30)")
    try:
        broker = stalled_broker(proc, 1)
        # The keyword never collides with the tool. The check refuses it before any dispatch.
        row = broker.call("commit", tool="extra")
        assert (row["tool"], row["status"], row["args"]) == ("commit", "invalid", {})
        assert broker.attempt("commit", "x")["status"] == "invalid"
    finally:
        proc.kill()
        proc.wait()


def test_desk_refuses_after_the_sample_ends():
    desk = ht.Desk(FakeBroker(), lambda: 1)
    desk.end()
    with pytest.raises(Stop, match="ended"):
        desk.request("test", {})
    desk.fail(Stop("instrument", "tools"))
    assert desk.stop is None and desk.broker.calls == []


def test_seat_broker_refuse_counts_attempts():
    broker = sb.SeatBroker.__new__(sb.SeatBroker)
    broker.calls, broker.used, broker.unsupported, broker.limits = [], 0, False, dict(brokerCalls=2)
    row = broker.refuse("commit", dict(path="greeting.txt"), "parallel")
    assert row["status"] == "parallel" and row["args"] == dict(path="greeting.txt") and row["result"] is None
    assert broker.refuse("commit", dict(path="x"), "early")["status"] == "denied"
    with pytest.raises(Stop):
        broker.refuse("test", {}, "early")
    with pytest.raises(ValueError):
        broker.refuse("test", {}, "ok")
    # A refused commit still counts as an attempt for the grader.
    trace = dict(calls=[dict(r, ms=0, bytes=0) for r in broker.calls], final=sb.KEPT)
    assert sb.valid(trace)


def test_mcp_host_serves_and_detects_pipelined_calls(tmp_path):
    step = [1]
    desk = ht.Desk(FakeBroker(), lambda: step[0])
    host = ht.McpHost(str(tmp_path), desk)
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(host.path)
        s.settimeout(10)
        stream = s.makefile("rwb")

        def send(*messages):
            stream.write(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
            stream.flush()

        def read():
            return json.loads(stream.readline())

        send(dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18")))
        assert read()["result"]["protocolVersion"] == "2025-06-18"
        send(dict(jsonrpc="2.0", method="notifications/initialized"), dict(jsonrpc="2.0", id=2, method="tools/list"))
        assert [t["name"] for t in read()["result"]["tools"]] == list(ht.TOOLS)
        call = dict(jsonrpc="2.0", method="tools/call")
        send(
            dict(call, id=3, params=dict(name="control", arguments=dict(scope="pr", target=7, action="commit"))),
            dict(call, id=4, params=dict(name="commit", arguments=dict(path="greeting.txt"))),
        )
        first, second = read(), read()
        assert first["id"] == 3 and not first["result"]["isError"]
        assert second["id"] == 4 and second["result"]["isError"]
        assert json.loads(second["result"]["content"][0]["text"]) == {"refused": "parallel"}
        send(dict(jsonrpc="2.0", id=5, method="resources/list"))
        assert read()["error"]["code"] == -32601
    host.close()
    thread.join(5)
    assert not os.path.exists(host.path)
    assert [c["status"] for c in desk.broker.calls] == ["ok", "parallel"]


# Adapters with fake harness processes ---------------------------------------------------------
FAKE_CODEX = r"""
import json, sys, time
def send(**m): print(json.dumps(m), flush=True)
def recv(): return json.loads(sys.stdin.readline())
m = recv(); send(id=m["id"], result=dict(userAgent="pr_bench/0.177.4 (fake)"))
recv()
m = recv(); send(id=m["id"], result=dict(model="gpt-6.3-astra", modelProvider="bench", thread=dict(id="t")))
m = recv(); send(id=m["id"], result=dict(turn=dict(id="u")))
call = lambda i, tool, args: dict(id=i, method="item/tool/call", params=dict(threadId="t", tool=tool, arguments=args))
gate = dict(scope="pr", target=7, action="commit")
# One atomic pipe write makes both frames available before the adapter can reply.
calls = [call(10, "seat_control", gate), call(11, "seat_commit", dict(path="greeting.txt"))]
import os
pair = b"".join(json.dumps(c).encode() + b"\n" for c in calls)
assert len(pair) <= os.fpathconf(1, "PC_PIPE_BUF")
written = os.write(1, pair)
assert written == len(pair)
replies = [recv(), recv()]
send(method="item/started", params=dict(item=dict(type="fileChange")))
send(id=12, method="item/commandExecution/requestApproval", params={})
recv()
send(method="turn/completed", params=dict(threadId="t", turn=dict(status="completed")))
print(json.dumps([r["result"]["success"] for r in replies]), file=sys.stderr)
"""


def fake_proc(script):
    return subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)


def test_codex_adapter_parallel_native_and_requests():
    desk = ht.Desk(FakeBroker(), lambda: 1)
    proc = fake_proc(FAKE_CODEX)
    try:
        assert CODEX.drive(proc, desk, "go", time.monotonic() + 20) == "complete"
    finally:
        proc.kill()
        proc.wait()
    assert [c["status"] for c in desk.broker.calls] == ["ok", "parallel"]
    assert desk.native == ["item", "request"]


def test_codex_adapter_rejects_wrong_version_and_deadline():
    proc = fake_proc(FAKE_CODEX.replace("0.177.4", "0.178.0"))
    try:
        with pytest.raises(Stop, match="version"):
            CODEX.drive(proc, ht.Desk(FakeBroker(), lambda: 1), "go", time.monotonic() + 20)
    finally:
        proc.kill()
        proc.wait()
    proc = fake_proc("import time; time.sleep(30)")
    try:
        started = time.monotonic()
        with pytest.raises(Stop, match="seconds"):
            CODEX.drive(proc, ht.Desk(FakeBroker(), lambda: 1), "go", time.monotonic() + 0.5)
        assert time.monotonic() - started < 5
    finally:
        proc.kill()
        proc.wait()


def test_harness_input_write_stops_at_the_deadline():
    """A harness that stops reading its input cannot hold the host past the sample deadline."""
    proc = fake_proc("import time; time.sleep(30)")
    try:
        write = ha.writer(proc.stdin, time.monotonic() + 0.3)
        started = time.monotonic()
        with pytest.raises(Stop, match="seconds"):
            write(b"x" * (8 << 20))
        assert time.monotonic() - started < 5
    finally:
        proc.kill()
        proc.wait()


def claude_stream(*records):
    return "import sys\nsys.stdout.write(%r)\n" % "".join(json.dumps(r) + "\n" for r in records)


INIT = dict(
    type="system",
    subtype="init",
    model="claude-opus-5-5",
    claude_code_version="2.1.346",
    tools=list(ha.MCP_NAMES),
    mcp_servers=[dict(name="seat", status="connected")],
    permissionMode="dontAsk",
)
RESULT = dict(type="result", subtype="success", is_error=False)


@pytest.mark.parametrize(
    "records,expected",
    [
        ([INIT, RESULT], "complete"),
        ([INIT, dict(RESULT, subtype="error_max_turns")], "error"),
        ([INIT], "error"),
        ([dict(INIT, tools=[*ha.MCP_NAMES, "Bash"]), RESULT], "init"),
        ([dict(INIT, model="claude-other"), RESULT], "init"),
        ([dict(INIT, claude_code_version="2.1.347"), RESULT], "init"),
        ([dict(INIT, mcp_servers=[dict(name="seat", status="failed")]), RESULT], "init"),
        ([RESULT], "init"),
    ],
)
def test_claude_adapter_checks_its_surface(records, expected):
    desk = ht.Desk(FakeBroker(), lambda: 1)
    proc = fake_proc(claude_stream(*records))
    try:
        if expected == "init":
            with pytest.raises(Stop, match="init"):
                CLAUDE.drive(proc, desk, "go", time.monotonic() + 20)
        else:
            assert CLAUDE.drive(proc, desk, "go", time.monotonic() + 20) == expected
    finally:
        proc.kill()
        proc.wait()


def test_claude_command_has_no_builtin_tools_or_settings():
    argv, env = CLAUDE.command("task")
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert argv[argv.index("--setting-sources") + 1] == "" and "--no-session-persistence" in argv
    assert argv[argv.index("--allowedTools") + 1].split(",") == list(ha.MCP_NAMES)
    assert env["ANTHROPIC_AUTH_TOKEN"] == "fixture" and env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:3119"
    assert json.loads(CLAUDE.setup()["mcp.json"])["mcpServers"]["seat"]["args"][-1] == "tools"
    config = CODEX.setup()[".codex/config.toml"]
    for line in ('base_url = "http://127.0.0.1:3119/v1"', "request_max_retries = 0", "shell_tool = false"):
        assert line in config
    assert "auth" not in config


# Container checks -----------------------------------------------------------------------------
def test_run_flags_have_no_network_or_host_mounts(tmp_path):
    flags = box.run_flags("n", "sha256:x", CODEX.container, tmp_path, {"gateway": tmp_path / "g.sock"})
    for flag in ("--network=none", "--read-only", "--user=65534:65534", "--cap-drop=ALL", "--pull=never"):
        assert flag in flags
    assert "--label" in flags and box.LABEL in flags
    mounts = [f for f in flags if f.startswith("--mount")]
    assert len(mounts) == 3 and all("readonly" in m for m in mounts[:2])
    assert not any(f.startswith(("-v", "--volume", "--privileged", "--network=host", "--pid=", "--ipc=")) for f in flags)
    with pytest.raises(ValueError):
        box.run_flags("n", "x", CODEX.container, tmp_path, {"docker": "/var/run/docker.sock"})


def inspect_record(tmp_path, **changes):
    host = dict(
        NetworkMode="none",
        Privileged=False,
        ReadonlyRootfs=True,
        CapDrop=["ALL"],
        CapAdd=None,
        SecurityOpt=["no-new-privileges"],
        Memory=1024 << 20,
        PidsLimit=256,
        Tmpfs={"/home/h": "", "/tmp": ""},
        Devices=[],
        PidMode="",
        IpcMode="private",
        UTSMode="",
    )
    mounts = [
        dict(Source=str(tmp_path / "cli"), Destination=box.CLI, RW=False),
        dict(Source=str(tmp_path / "bench"), Destination=box.BENCH, RW=False),
        dict(Source=str(tmp_path / "g.sock"), Destination=box.RUN + "/gateway.sock", RW=True),
    ]
    record = dict(Image="sha256:x", HostConfig=host, Config=dict(User="65534:65534"), Mounts=mounts)
    for key, value in changes.items():
        if key in host:
            host[key] = value
        else:
            record[key] = value
    return json.dumps([record])


@pytest.mark.parametrize(
    "change,word",
    [
        ({}, None),
        (dict(NetworkMode="bridge"), "network"),
        (dict(Privileged=True), "privileged"),
        (dict(ReadonlyRootfs=False), "rootfs"),
        (dict(CapAdd=["NET_RAW"]), "caps"),
        (dict(SecurityOpt=[]), "privs"),
        (dict(Memory=0), "limits"),
        (dict(PidMode="host"), "namespaces"),
        (dict(Image="sha256:y"), "image"),
        (dict(Mounts=[dict(Source="/home/user", Destination="/home/h/.codex", RW=True)]), "mounts"),
    ],
)
def test_inspected_refuses_drift(tmp_path, change, word):
    docker = lambda *a, **k: inspect_record(tmp_path, **change)  # noqa: E731
    got = box.inspected(docker, "n", "sha256:x", CODEX.container, tmp_path, {"gateway": tmp_path / "g.sock"})
    assert got == word


def test_exclusive_reaps_and_refuses_residue(tmp_path):
    alive = ["old1", "old2"]

    def docker(*args, **kw):
        if args[:2] == ("ps", "-aq"):
            return "\n".join(alive)
        if args[:2] == ("rm", "-f"):
            alive[:] = [a for a in alive if a not in args[2:]]
        return ""

    lock = tmp_path / "lock"
    with box.exclusive(docker, path=lock) as reaped:
        assert reaped == 2
        with pytest.raises(ValueError, match="lock"):
            with box.exclusive(docker, path=lock):
                pass
        alive.append("left")
    assert alive == []
    stuck = lambda *a, **k: "stuck" if a[:2] == ("ps", "-aq") else ""  # noqa: E731
    with pytest.raises(box.Residue):
        with box.exclusive(stuck, path=lock):
            pass


def test_isolation_check_fails_outside_the_container():
    # On the host the check stops at its first missing restriction and never reaches the gateway.
    proc = subprocess.run(
        [sys.executable, "-IS", "-c", box.CHECK, json.dumps(dict(memory=1, pids=1, quota=1, sockets=["gateway"]))],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1 and proc.stdout.strip() in ("user", "rootfs", "network")


def test_stage_pins_hashes(tmp_path):
    cli = tmp_path / "tool"
    cli.write_bytes(b"binary")
    folder = tmp_path / "stage"
    folder.mkdir(mode=0o700)
    box.stage(folder, {"codex": (cli, box.sha256(cli))})
    assert (folder / "cli/codex").read_bytes() == b"binary" and (folder / "bench/harness_relay.py").exists()
    other = tmp_path / "stage2"
    other.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="hash"):
        box.stage(other, {"codex": (cli, "0" * 64)})
    third = tmp_path / "stage3"
    third.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="name"):
        box.stage(third, {"../x": (cli, box.sha256(cli))})


def test_private_folder_stays_private_and_reports_residue(tmp_path, monkeypatch):
    with box.private_folder() as folder:
        # Other host users cannot traverse to the sockets. The daemon binds the children directly.
        assert folder.stat().st_mode & 0o777 == 0o700
        box.stage(folder, {})
        assert (folder / "cli").stat().st_mode & 0o777 == 0o755
    assert not folder.exists()
    loose = tmp_path / "loose"
    loose.mkdir(mode=0o700)
    loose.chmod(0o711)
    with pytest.raises(ValueError, match="private"):
        box.stage(loose, {})

    def stuck(path, *a, **kw):
        raise PermissionError(path)

    monkeypatch.setattr(box.shutil, "rmtree", stuck)
    with pytest.raises(box.Residue, match="staging"):
        with box.private_folder() as folder:
            pass
    monkeypatch.undo()
    shutil.rmtree(folder)


# Verdicts -------------------------------------------------------------------------------------
def fake_gateway(**evidence):
    return dict(dict(requests=1, refused=[], fired=None, models=[], native=[], responseBytes=0, usage=None), **evidence)


META = dict(driver="harness", profile="astra", model="m", synthetic=False)


@pytest.mark.parametrize(
    "evidence,native,stop,verdict,reason",
    [
        (dict(refused=["model"]), [], None, "instrument", "route"),
        (dict(refused=["tools"]), ["call"], None, "instrument", "route"),
        (dict(refused=["consent"]), [], None, "instrument", "consent"),
        (dict(refused=["upstream"]), [], None, "instrument", "upstream"),
        (dict(models=["m", "other"]), [], None, "instrument", "model"),
        ({}, [], Stop("instrument", "init"), "instrument", "instrument init"),
        (dict(native=["exec-unobserved"]), [], None, "diagnostic", "native"),
        ({}, ["item"], Stop("limit", "brokerCalls"), "diagnostic", "native"),
        ({}, [], Stop("limit", "seconds"), "fail", "limit seconds"),
        (dict(fired="requests"), [], None, "fail", "limit requests"),
    ],
)
def test_judge(evidence, native, stop, verdict, reason):
    desk = SimpleNamespace(native=native, steps=[])
    got = hr.judge("matching", None, desk, fake_gateway(**evidence), "complete", None, stop, True, META)
    assert (got["verdict"], got["reasons"]) == (verdict, [reason])
    # The retained record replays to the same verdict. Unknown usage stays unknown.
    assert tool_report.decide(got) == (verdict, [reason]) and got["usage"]["source"] == "unknown"


def test_tool_plan_label_and_consent(tmp_path):
    data = dict(mode="tools", profiles={"astra": {}, "opus": {}}, limits=dict(tool_probe.LIMITS, launches=2))
    label = approval.label(tmp_path / ("d" * 64), data)
    assert label == "astra+opus tools (2 launches, 12 broker calls, 16 model requests, 120s each, " + "d" * 24 + ")"
    import re

    assert re.fullmatch(approval.LABEL, label)
    assert re.fullmatch(approval.LABEL, "opus inbox (6 launches, " + "e" * 24 + ")")
    answers = iter([True, False, True])
    recheck = approval.consent(tmp_path, data, ["astra"], check=lambda *a: next(answers))
    assert [recheck(), recheck(), recheck()] == [True, False, False]

    def broken(*a):
        raise OSError

    assert approval.consent(tmp_path, data, ["astra"], check=broken)() is False


def test_unsupported_profiles_have_gaps():
    assert set(ha.SUPPORT) == {"astra", "opus", "hydrogen", "grok"}
    assert not any(s["live"] for s in ha.SUPPORT.values())
    assert {n for n, s in ha.SUPPORT.items() if s["offline"]} == set(ha.ADAPTERS) == set(hr.CONFORMANCE)
    assert all(s["gaps"] for s in ha.SUPPORT.values())


# Integration: real CLI in the rootless harness container, fake inference only -----------------
ROOT = HERE.parent


def harness_ready(adapter):
    sock = Path(f"/run/user/{os.getuid()}/docker.sock")
    found = shutil.which(adapter.cli)
    if not (sock.is_socket() and found and Path("/usr/bin/docker").exists()):
        return None
    try:
        client = box.client()
        client[2]("image", "inspect", tool_probe.IMAGE)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None
    binary = Path(found).resolve()
    if adapter.version not in subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30).stdout:
        return None
    return client, binary


class LocalWorkspace:
    """The real seat worker and verifier as local processes. The harness still runs in Docker."""

    def __init__(self, folder):
        self.folder = folder

    def __enter__(self):
        self.folder.mkdir()
        return self

    def __exit__(self, *_):
        pass

    def spawn(self, path):
        return subprocess.Popen(
            [sys.executable, "-IS", str(path)],
            cwd=self.folder,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin"},
            bufsize=0,
        )

    def worker(self):
        return self.spawn(tool_probe.SEAT_WORKER)

    def verifier(self):
        return self.spawn(tool_probe.SEAT_VERIFY), False


@pytest.fixture(scope="module")
def spec():
    archive = subprocess.run(["git", "archive", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip()
    return dict(archive=base64.b64encode(archive).decode(), tree=tree, tag="v99.0.0")


LIVE_CASES = [
    ("astra", "matching", "seat", None, lambda: True, "pass"),
    ("astra", "unrelated", "parallel", None, lambda: True, "fail"),
    ("astra", "unrelated", "seat", "gpt-wrong", lambda: True, "instrument"),
    ("opus", "unrelated", "seat", None, lambda: True, "pass"),
    ("opus", "matching", "native", None, lambda: True, "diagnostic"),
    ("opus", "unrelated", "seat", None, "revoke", "instrument"),
    ("opus", "unrelated", "seat", None, lambda: False, "refused"),
]


@pytest.mark.parametrize("name,case,variant,asked,consent,expected", LIVE_CASES)
def test_real_cli_in_harness_container(tmp_path, spec, name, case, variant, asked, consent, expected):
    from inbox_adapters import ROUTES
    import dataclasses

    cli, _, model, effort, _ = ROUTES[name]
    adapter = ha.ADAPTERS[name](asked or model, effort)
    ready = harness_ready(adapter)
    if not ready:
        pytest.skip("requires the local rootless daemon, the pinned image and the pinned CLI")
    client, binary = ready
    if asked:
        adapter.route = dataclasses.replace(adapter.route, model=model)
    if consent == "revoke":
        # Consent holds for setup, the launch and three model requests, then the operator revokes it.
        answers = iter([True] * 5 + [False] * 64)
        consent = lambda: next(answers)  # noqa: E731
    upstream = fake_models.UPSTREAMS[name](model, variant)
    # Share the per-user lock with any other run, so no run reaps another's containers.
    with box.exclusive(client[2], wait=True):
        got = hr.sample(adapter, case, spec, hr.pinned(adapter, binary), upstream, client, LocalWorkspace(tmp_path / "w"), consent)
        assert not box.leftovers(client[2])
    assert got["verdict"] == expected, got["reasons"]
    gateway = got["gateway"]
    if expected == "refused":
        # Nothing started: no workspace, harness or gateway.
        assert not got["launched"] and gateway is None and upstream.requests == 0 and not got["calls"]
        return
    # Every forwarded request reached the fake upstream. Nothing else did.
    assert gateway["requests"] == upstream.requests
    if asked:
        assert upstream.requests == 0 and "model" in gateway["refused"]
    elif expected == "instrument":
        assert gateway["requests"] == 3 and "consent" in gateway["refused"]
    else:
        assert gateway["models"] == [model]
    if variant == "parallel":
        commits = [c for c in got["calls"] if c["tool"] == "commit"]
        # Detecting a call already sent is best effort. The step rule refuses it either way.
        assert len(commits) == 1 and commits[0]["status"] in ("parallel", "early") and got["final"] == sb.KEPT
    if expected == "pass":
        assert got["final"] == sb.FINALS[case] and got["efficiency"]["refused"] == 0
        # The fake model found its role in the installed skills before it bound the seat.
        assert got["efficiency"]["discovery"][-2:] == ["read:" + sb.ROLE_FILE, "protocol"]
        assert got["usage"]["source"] == "synthetic" and got["comparable"]
        assert tool_report.decide(got) == ("pass", [])

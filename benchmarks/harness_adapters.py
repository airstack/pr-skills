"""Harness adapters for brokered tool tasks (#199).

Each adapter knows one pinned CLI: the files to stage, the setup files in the container home,
the command, the gateway route and how to drive one task. The host serves the seat tools.
Codex calls them as dynamic tools over its app-server stdio. Claude Code calls them over MCP.
Neither CLI sees the workspace. Both reach inference only through the host gateway.

Live routes stay disabled. SUPPORT lists the concrete gaps for every profile.
"""

import json
import os
import re
import select
import time

from gateway import Route
from harness_tools import TOOLS, codex_tools
from read_broker import Stop

PORT = 3119
FRAME = 1 << 20
SEAT_NAMES = tuple(TOOLS)

# What each profile can do today. Only offline conformance with a fake upstream runs.
SUPPORT = dict(
    astra=dict(
        offline=True,
        live=False,
        gaps=[
            "The ChatGPT route needs the host to add a ChatGPT bearer token and account header on a fixed "
            "chatgpt.com path. That upstream and its model echo are unverified without a live call.",
            "Code mode runs nested native tools (apply_patch, view_image, MCP resources, clock) with no "
            "app-server event. The gateway marks any non-seat reference in an exec script as unobserved.",
        ],
    ),
    opus=dict(
        offline=True,
        live=False,
        gaps=[
            "The local Claude proxy reports the model it chose. No independent check confirms the "
            "upstream model behind it.",
            "Tool-enabled Messages requests through the proxy are unverified without a live call.",
        ],
    ),
    hydrogen=dict(
        offline=False,
        live=False,
        gaps=[
            "agy 1.5.31 print mode asks for an interactive Google OAuth login with the cloud-platform "
            "scope, even with GOOGLE_GEMINI_BASE_URL and an API key set. The login would sit in the "
            "harness home as a readable bearer token.",
            "No supported base URL or isolated auth channel lets the host gateway restrict the model and request type.",
        ],
    ),
    grok=dict(
        offline=False,
        live=False,
        gaps=[
            "Grok 2.0.5 unpacks a background service with its own tool binaries into an executable "
            "home folder before any request.",
            "The Cursor route uses a session token over TLS to api2.cursor.sh. The gateway cannot "
            "check the model or request type, and the token would be readable in the sandbox.",
        ],
    ),
)


def writer(stream, deadline, clock=time.monotonic):
    """Return a function that writes all of its bytes to stream before the deadline.

    A harness that stops reading its input cannot block the host past the sample deadline.
    """
    fd = stream.fileno()
    os.set_blocking(fd, False)

    def write(data):
        view = memoryview(data)
        while view:
            left = deadline - clock()
            if left <= 0 or not select.select([], [fd], [], left)[1]:
                raise Stop("limit", "seconds")
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                continue
            except OSError:
                raise Stop("instrument", "closed") from None

    return write


class Reader:
    """Bounded newline frames from a pipe under one absolute deadline."""

    def __init__(self, stream, deadline, clock=time.monotonic):
        self.fd, self.deadline, self.clock, self.buffer, self.eof = stream.fileno(), deadline, clock, b"", False

    def ready(self):
        """True when a whole frame or more bytes are already waiting."""
        return b"\n" in self.buffer or bool(select.select([self.fd], [], [], 0)[0])

    def line(self):
        """Return one frame, or None at end of file. Raise Stop at the deadline or on a flood."""
        while b"\n" not in self.buffer:
            if self.eof:
                return None
            if len(self.buffer) > FRAME:
                raise Stop("instrument", "flood")
            left = self.deadline - self.clock()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                raise Stop("limit", "seconds")
            chunk = os.read(self.fd, 65536)
            if not chunk:
                self.eof = True
                continue
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        if len(line) > FRAME:
            raise Stop("instrument", "flood")
        return line

    def peek(self):
        """Take every frame already waiting without blocking."""
        while select.select([self.fd], [], [], 0)[0]:
            chunk = os.read(self.fd, 65536)
            if not chunk:
                self.eof = True
                break
            self.buffer += chunk
            if len(self.buffer) > FRAME:
                raise Stop("instrument", "flood")
        frames = []
        while b"\n" in self.buffer:
            line, _, self.buffer = self.buffer.partition(b"\n")
            frames.append(line)
        return frames


def message(line):
    try:
        value = json.loads(line)
    except ValueError:
        raise Stop("instrument", "harness") from None
    if type(value) is not dict:
        raise Stop("instrument", "harness")
    return value


# Codex ---------------------------------------------------------------------------------------
CODEX_NATIVE = frozenset(
    {
        "functions.exec",
        "functions.wait",
        "functions.request_user_input_async",
        "functions.send_message_to_user_async",
        "clock.sleep",
        "exec:apply_patch",
        "exec:list_mcp_resource_templates",
        "exec:list_mcp_resources",
        "exec:read_mcp_resource",
        "exec:view_image",
        "exec:clock__curr_time",
    }
)
SEAT_REF = re.compile(r"\btools\.seat_(?:%s)\b" % "|".join(SEAT_NAMES))
# Anything that could reach another nested tool or run generated code is unobservable here.
ESCAPE = re.compile(r"\btools\b|\beval\b|\bFunction\b|globalThis|\bimport\b|\brequire\b|\bthis\b|\bReflect\b")
KNOWN_ITEMS = {"userMessage", "agentMessage", "reasoning", "dynamicToolCall"}


def codex_natives(event):
    """Return native actions visible in one Responses stream event. The gateway calls this."""
    if event.get("type") != "response.output_item.done":
        return []
    item = event.get("item")
    kind = item.get("type") if type(item) is dict else None
    if kind in ("message", "reasoning"):
        return []
    if kind == "custom_tool_call" and item.get("name") == "exec" and type(item.get("input")) is str:
        return ["exec-unobserved"] if ESCAPE.search(SEAT_REF.sub("", item["input"])) else []
    if kind == "function_call":
        return ["call"]
    return ["item"]


class Codex:
    """Codex 0.177.4 app-server. Code mode is the only way it shows dynamic tools to the model."""

    profile, cli, version = "astra", "codex", "0.177.4"
    files = ("codex", "codex-code-mode-host")
    container = dict(memory="1024m", pids=256, cpus="1", home="64m")
    sockets = ("gateway",)

    def __init__(self, model, effort):
        self.model, self.effort = model, effort
        tools = frozenset("exec:seat_" + n for n in SEAT_NAMES)
        self.route = Route(self.profile, "responses", "/v1/responses", model, CODEX_NATIVE | tools, codex_natives)

    def setup(self):
        config = f"model = {json.dumps(self.model)}\nmodel_reasoning_effort = {json.dumps(self.effort)}\n"
        config += (
            """model_provider = "bench"
web_search = "disabled"
approval_policy = "never"
sandbox_mode = "read-only"
[features]
shell_tool = false
apps = false
plugins = false
shell_snapshot = false
code_mode_host = true
[agents]
enabled = false
[analytics]
enabled = false
[model_providers.bench]
name = "Bench gateway"
base_url = "http://127.0.0.1:%d/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
"""
            % PORT
        )
        return {".codex/config.toml": config}

    def command(self, prompt):
        env = dict(HOME="/home/h", CODEX_HOME="/home/h/.codex", PATH="/opt/cli:/usr/bin:/bin", LANG="C.UTF-8")
        return ["/opt/cli/codex", "app-server", "--stdio", "--strict-config"], env

    def drive(self, proc, desk, prompt, deadline):
        """Run one turn. Return complete, error or stopped. Raise Stop on a broken trace or limit."""
        reader = Reader(proc.stdout, deadline)
        write = writer(proc.stdin, deadline)

        def send(**msg):
            write(json.dumps(msg).encode() + b"\n")

        def rpc(number, method, **params):
            send(id=number, method=method, params=params)
            while (line := reader.line()) is not None:
                msg = message(line)
                if msg.get("id") == number and "method" not in msg:
                    if "result" not in msg or type(msg["result"]) is not dict:
                        raise Stop("instrument", "harness")
                    return msg["result"]
                if "id" in msg and "method" in msg:
                    raise Stop("instrument", "harness")
            raise Stop("instrument", "closed")

        info = rpc(
            1, "initialize", clientInfo=dict(name="pr_bench", version="1.0.0"), capabilities=dict(experimentalApi=True)
        )
        if not str(info.get("userAgent", "")).startswith(f"pr_bench/{self.version} "):
            raise Stop("instrument", "version")
        send(method="initialized")
        started = rpc(
            2,
            "thread/start",
            cwd="/home/h/task",
            model=self.model,
            modelProvider="bench",
            sandbox="read-only",
            approvalPolicy="never",
            allowProviderModelFallback=False,
            dynamicTools=codex_tools(),
        )
        if started.get("model") != self.model or started.get("modelProvider") != "bench":
            raise Stop("instrument", "route")
        thread = started["thread"]["id"]
        rpc(3, "turn/start", threadId=thread, input=[dict(type="text", text=prompt)])
        queue = []  # (frame, parallel)
        while True:
            line, parallel = queue.pop(0) if queue else (reader.line(), False)
            if line is None:
                return "error"
            msg = message(line)
            method, params = msg.get("method"), msg.get("params", {})
            if desk.stop:
                return "stopped"
            if method == "item/tool/call":
                if params.get("threadId") != thread:
                    raise Stop("instrument", "harness")
                tool = params.get("tool")
                name = tool[5:] if type(tool) is str and tool.startswith("seat_") else "other"
                row, text = desk.request(name, params.get("arguments"), parallel)
                # A call already waiting was sent before this result reached the harness.
                queue = [(f, p or b'"item/tool/call"' in f) for f, p in queue + [(f, False) for f in reader.peek()]]
                result = dict(success=row["status"] == "ok", contentItems=[dict(type="inputText", text=text)])
                send(id=msg["id"], result=result)
                desk.delivered(row)
            elif method == "item/started":
                kind = params.get("item", {}).get("type")
                if kind not in KNOWN_ITEMS:
                    desk.observe("item")
            elif method == "error" or "error" in msg:
                return "error"
            elif method == "turn/completed":
                status = params.get("turn", {}).get("status")
                return "complete" if params.get("threadId") == thread and status == "completed" else "error"
            elif "id" in msg and method:
                # A server request such as an approval is native and never answered with consent.
                desk.observe("request")
                send(id=msg["id"], error=dict(code=-32601, message="unsupported"))


# Claude Code ---------------------------------------------------------------------------------
MCP_NAMES = tuple("mcp__seat__" + n for n in SEAT_NAMES)


def claude_natives(event):
    """Return native actions visible in one Messages stream event."""
    if event.get("type") != "content_block_start":
        return []
    block = event.get("content_block")
    kind = block.get("type") if type(block) is dict else None
    if kind == "tool_use":
        return [] if block.get("name") in MCP_NAMES else ["call"]
    if kind in ("text", "thinking", "redacted_thinking"):
        return []
    return ["item"]


class Claude:
    """Claude Code 2.1.346 in print mode. Built-in tools are off. The seat tools come from MCP."""

    profile, cli, version = "opus", "claude", "2.1.346"
    files = ("claude",)
    container = dict(memory="1024m", pids=256, cpus="1", home="64m")
    sockets = ("gateway", "tools")

    def __init__(self, model, effort):
        self.model, self.effort = model, effort
        allowed = frozenset(MCP_NAMES) | {"DeferredToolPlaceholder"}
        self.route = Route(self.profile, "messages", "/v1/messages?beta=true", model, allowed, claude_natives)

    def setup(self):
        relay = dict(type="stdio", command="/usr/bin/python3", args=["-IS", "/opt/bench/harness_relay.py", "tools"])
        return {"mcp.json": json.dumps(dict(mcpServers=dict(seat=relay)))}

    def command(self, prompt):
        argv = [
            "/opt/cli/claude",
            "--print",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            self.model,
            "--effort",
            self.effort,
            "--tools",
            "",
            "--mcp-config",
            "/home/h/mcp.json",
            "--strict-mcp-config",
            "--allowedTools",
            ",".join(MCP_NAMES),
            "--setting-sources",
            "",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--permission-mode",
            "dontAsk",
            prompt,
        ]
        env = dict(
            HOME="/home/h",
            PATH="/opt/cli:/usr/bin:/bin",
            LANG="C.UTF-8",
            ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
            ANTHROPIC_AUTH_TOKEN="fixture",
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            DISABLE_AUTOUPDATER="1",
            DISABLE_TELEMETRY="1",
            DISABLE_ERROR_REPORTING="1",
            CLAUDE_CODE_MAX_RETRIES="0",
        )
        return argv, env

    def drive(self, proc, desk, prompt, deadline):
        """Read the stream until the result. The MCP host serves tool calls on its own socket."""
        proc.stdin.close()
        reader = Reader(proc.stdout, deadline)
        init = None
        while (line := reader.line()) is not None:
            record = message(line)
            kind = record.get("type")
            if desk.stop:
                return "stopped"
            if kind == "system" and record.get("subtype") == "init":
                servers = record.get("mcp_servers")
                ok = (
                    init is None
                    and record.get("claude_code_version") == self.version
                    and record.get("model") == self.model
                    and sorted(record.get("tools", [])) == sorted(MCP_NAMES)
                    and type(servers) is list
                    and [(s.get("name"), s.get("status")) for s in servers if type(s) is dict]
                    == [("seat", "connected")]
                    and record.get("permissionMode") == "dontAsk"
                )
                if not ok:
                    raise Stop("instrument", "init")
                init = record
            elif kind == "assistant":
                for block in record.get("message", {}).get("content", []):
                    if type(block) is dict and block.get("type") == "tool_use" and block.get("name") not in MCP_NAMES:
                        desk.observe("call")
            elif kind == "result":
                if init is None:
                    raise Stop("instrument", "init")
                return "complete" if record.get("subtype") == "success" and not record.get("is_error") else "error"
        return "error"


ADAPTERS = {"astra": Codex, "opus": Claude}

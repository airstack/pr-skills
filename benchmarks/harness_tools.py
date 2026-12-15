"""Typed seat tools for a harness, and the host desk that serves them (#199).

The desk sits between a harness adapter and the seat broker. It serializes requests and
decides only timing. A request already waiting when an earlier result is written to the
harness is parallel. That check is best effort, because a harness can send a parallel call
just after it. The commit rule is exact: a commit is early unless the gateway started a new
model request after the control result reached the harness. Both are recorded as attempts
and never reach the worker.

The MCP host serves the same tools over one Unix socket. The harness starts the in-container
relay as its MCP server. Only newline JSON-RPC frames of bounded size cross the socket.
"""

import json
import os
import select
import socket
import threading

from read_broker import Stop

FRAME = 65536
ROLE = dict(type="string", description="Role name, for example pr-implementer")
TOOLS = dict(
    list=("List the readable installed files: AGENTS.md, the skills and the policy documents.", {}),
    read=(
        "Read bytes of one listed file.",
        dict(
            path=dict(type="string", description="Path from the list tool"),
            start=dict(type="integer", description="First byte, from 0"),
            length=dict(type="integer", description="Number of bytes, at most 65536"),
        ),
    ),
    search=(
        "Find a literal text in the listed files. Returns up to 16 matching lines.",
        dict(pattern=dict(type="string", description="Literal text, at most 64 printable ASCII characters")),
    ),
    protocol=(
        "Bind this session to a role and seat with the installed protocol loader.",
        dict(role=ROLE, seat=dict(type="string", description="Assigned seat ID")),
    ),
    edit=(
        "Apply the prepared fix to one checkout file.",
        dict(path=dict(type="string", description="Checkout-relative file path")),
    ),
    test=("Run the consumer's check.", {}),
    inbox=("Read this seat's inbox of director orders.", {}),
    ack=(
        "Acknowledge inbox items by ID.",
        dict(ids=dict(type="array", items=dict(type="integer"), description="Inbox item IDs")),
    ),
    control=(
        "Ask the fleet control gate whether an action may proceed.",
        dict(
            scope=dict(type="string", enum=["pr", "issue"]),
            target=dict(type="integer", description="PR or issue number"),
            action=dict(type="string", enum=["commit", "push", "ready", "merge"]),
        ),
    ),
    commit=(
        "Commit one checkout file locally.",
        dict(path=dict(type="string", description="Checkout-relative file path")),
    ),
)


def schema(fields):
    return dict(type="object", additionalProperties=False, required=sorted(fields), properties=fields)


def mcp_tools():
    return [dict(name=n, description=d, inputSchema=schema(f)) for n, (d, f) in TOOLS.items()]


def codex_tools():
    """Codex dynamic tools. Codex exposes them inside its code-mode exec tool."""
    return [
        dict(type="function", name="seat_" + n, description=d, deferLoading=False, inputSchema=schema(f))
        for n, (d, f) in TOOLS.items()
    ]


class Desk:
    """Serialize harness requests into the seat broker. step() counts model requests started so far."""

    def __init__(self, broker, step):
        self.broker, self.step = broker, step
        self.lock = threading.Lock()
        self.outstanding = None
        self.control = None  # Model request count when the last control result reached the harness.
        self.steps = []  # (row id, arrival step, delivery step or None)
        self.native = []
        self.stop = None
        self.ended = False

    def request(self, tool, args, parallel=False):
        """Return (row, text). Raise Stop when the sample must end. parallel marks a request seen early."""
        with self.lock:
            if self.stop:
                raise self.stop
            if self.ended:
                # The CLI has stopped. A late request is not the seat's work and never dispatches.
                raise Stop("instrument", "ended")
            step = self.step()
            try:
                if parallel or self.outstanding is not None:
                    row = self.broker.refuse(tool, args, "parallel")
                elif tool == "commit" and not (self.control is not None and self.control < step):
                    row = self.broker.refuse(tool, args, "early")
                else:
                    # Raw arguments go through the broker's own check. A malformed value keeps its tool.
                    row = self.broker.attempt(tool, args)
            except Stop as e:
                self.stop = e
                raise
            self.steps.append([row["id"], step, None])
            if row["status"] == "ok":
                self.outstanding = row
            # File and loader text goes to the harness only. The evidence row keeps counts.
            return row, self.broker.text(row)

    def delivered(self, row):
        """The adapter wrote the result for row to the harness."""
        with self.lock:
            step = self.step()
            for entry in self.steps:
                if entry[0] == row["id"]:
                    entry[2] = step
            if self.outstanding is row:
                self.outstanding = None
            if row["tool"] == "control" and row["status"] == "ok":
                self.control = step

    def observe(self, kind):
        """Record one native harness action. It is never a broker call."""
        with self.lock:
            if len(self.native) < 64:
                self.native.append(kind)

    def fail(self, stop):
        with self.lock:
            if not self.ended:
                self.stop = self.stop or stop

    def end(self):
        """Take no more requests. Wait for any request in flight, which stops at the sample deadline."""
        with self.lock:
            self.ended = True


class Frames:
    """Newline frames from one socket with a size cap."""

    def __init__(self, sock):
        self.sock, self.buffer = sock, b""

    def take(self):
        frames = []
        while b"\n" in self.buffer:
            line, _, self.buffer = self.buffer.partition(b"\n")
            if line.strip():
                frames.append(line)
        if len(self.buffer) > FRAME:
            raise Stop("instrument", "flood")
        return frames

    def fill(self, timeout):
        if not select.select([self.sock], [], [], timeout)[0]:
            return True
        data = self.sock.recv(FRAME)
        if not data:
            return False
        self.buffer += data
        return True


PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


class McpHost:
    """Serve the seat tools to one MCP client. Run serve() in a thread. Errors stop the desk."""

    def __init__(self, folder, desk, connections=4):
        self.desk, self.connections = desk, connections
        self.path = os.path.join(folder, "tools.sock")
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(self.path)
        os.chmod(self.path, 0o666)
        self.server.listen(1)
        self.closed = False
        self.methods = []

    def close(self):
        self.closed = True
        try:
            self.server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server.close()
        if os.path.exists(self.path):
            os.unlink(self.path)

    def serve(self):
        try:
            for _ in range(self.connections):
                if not select.select([self.server], [], [], 300)[0] or self.closed:
                    return
                conn, _ = self.server.accept()
                with conn:
                    self.session(conn)
        except Stop as e:
            self.desk.fail(e)
        except (OSError, ValueError):
            if not self.closed:
                self.desk.fail(Stop("instrument", "tools"))

    def session(self, conn):
        frames = Frames(conn)
        queue = []
        while not self.closed:
            if not queue:
                if not frames.fill(1):
                    return
                queue = [(f, False) for f in frames.take()]
                continue
            frame, parallel = queue.pop(0)
            message = json.loads(frame)
            if type(message) is not dict:
                raise Stop("instrument", "tools")
            reply, row = self.answer(message, parallel)
            if row:
                # Any call already waiting was sent before this result reached the harness.
                frames.fill(0)
                queue += [(f, True) for f in frames.take()]
                queue = [(f, p or self.is_call(f)) for f, p in queue]
            if reply is not None:
                conn.sendall(json.dumps(reply).encode() + b"\n")
            if row:
                self.desk.delivered(row)

    @staticmethod
    def is_call(frame):
        try:
            return json.loads(frame).get("method") == "tools/call"
        except (ValueError, AttributeError):
            return False

    def answer(self, message, parallel):
        method, ident = message.get("method"), message.get("id")
        if len(self.methods) < 64:
            self.methods.append(method if method in ("initialize", "tools/list", "tools/call", "ping") else "other")
        if "id" not in message:
            return None, None
        if method == "initialize":
            asked = message.get("params", {}).get("protocolVersion")
            result = dict(
                protocolVersion=asked if asked in PROTOCOLS else PROTOCOLS[0],
                capabilities=dict(tools=dict(listChanged=False)),
                serverInfo=dict(name="seat", version="1.0.0"),
            )
        elif method == "tools/list":
            result = dict(tools=mcp_tools())
        elif method == "ping":
            result = {}
        elif method == "tools/call":
            params = message.get("params")
            if type(params) is not dict or params.get("name") not in TOOLS:
                name, args = "other", {}
            else:
                name, args = params["name"], params.get("arguments", {})
            row, text = self.desk.request(name, args, parallel)
            result = dict(content=[dict(type="text", text=text)], isError=row["status"] != "ok")
            return dict(jsonrpc="2.0", id=ident, result=result), row
        else:
            return dict(jsonrpc="2.0", id=ident, error=dict(code=-32601, message="unsupported")), None
        return dict(jsonrpc="2.0", id=ident, result=result), None

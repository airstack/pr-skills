"""Host-owned inference gateway for one tool-enabled sample (#199).

The harness reaches the gateway only through one Unix socket bound into its container. The
gateway accepts one request type on one path for one model. It never forwards CONNECT, an
absolute URL, a host chosen by the harness or a redirect. It owns the credential and adds it
only on the fixed upstream connection. It forwards one request at a time, rechecks consent
before each request, counts every request it forwards and enforces the advertised caps.

The gateway records only fixed refusal reasons, counts, sizes and the models it saw. It keeps
no request or response body.
"""

from dataclasses import dataclass
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import socketserver
import threading
import time

REFUSALS = (
    "method",
    "path",
    "framing",
    "size",
    "json",
    "kind",
    "model",
    "tools",
    "concurrent",
    "requests",
    "consent",
    "closed",
    "unarmed",
    "seconds",
)
MODELS = 8
EVENT = 1 << 20


@dataclass(frozen=True)
class Route:
    """One approved route. kind is responses or messages. tools lists every tool the harness may declare."""

    name: str
    kind: str
    path: str
    model: str
    tools: frozenset
    natives: object = None  # Returns the native actions visible in one stream event.


NESTED = re.compile(r"^### `([A-Za-z0-9_.-]{1,64})`$", re.M)


def names(kind, tools, prefix=""):
    """Return the names in one tool list, or None when a shape is unknown."""
    if type(tools) is not list:
        return None
    found = set()
    for t in tools:
        if type(t) is not dict or type(t.get("name")) is not str:
            return None
        name = prefix + t["name"]
        if kind == "responses" and t.get("type") == "namespace":
            # Codex groups tools by namespace. Every member is checked.
            inner = names(kind, t.get("tools"), name + ".")
            if inner is None:
                return None
            found |= inner
            continue
        found.add(name)
        if kind == "responses" and t.get("type") == "custom" and t["name"] == "exec":
            # Code mode lists the tools that its scripts may call in the exec description.
            text = t.get("description")
            if type(text) is not str:
                return None
            found |= {"exec:" + n for n in NESTED.findall(text)}
    return found


def declared(kind, body):
    """Return every tool name a request offers the model, or None when the shape is unknown."""
    found = names(kind, body.get("tools", []))
    if kind == "responses" and found is not None:
        for item in body["input"]:
            if type(item) is dict and item.get("type") == "additional_tools":
                more = names(kind, item.get("tools"))
                if more is None:
                    return None
                found |= more
    return found


def shaped(kind, body):
    if kind == "responses":
        # One tool call per model response. The harness must not ask for parallel calls.
        return (
            type(body.get("input")) is list and body.get("stream") is True and body.get("parallel_tool_calls") is False
        )
    return type(body.get("messages")) is list and body.get("stream") is True


class Loopback:
    """A fixed upstream on loopback. The harness never learns the token or any other path."""

    def __init__(self, port, path, token, scheme="Bearer"):
        if not (type(port) is int and 0 < port < 65536 and token and "\n" not in token and "\r" not in token):
            raise ValueError("invalid upstream")
        self.port, self.path, self.token, self.scheme = port, path, token, scheme
        self.conn = None

    def close(self):
        if self.conn:
            self.conn.close()

    def open(self, body, headers, seconds):
        conn = self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=seconds)
        headers = dict(headers, Authorization=f"{self.scheme} {self.token}")
        conn.request("POST", self.path, body, headers)
        response = conn.getresponse()
        # Never follow a redirect or pass its location on.
        status = 502 if 300 <= response.status < 400 else response.status

        def chunks():
            try:
                while chunk := response.read1(65536):
                    yield chunk
            finally:
                conn.close()

        return status, response.getheader("Content-Type", "application/json"), chunks()


MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}")


class Events:
    """Split a server-sent event stream into JSON events. Nothing here changes the bytes."""

    def __init__(self, gateway):
        self.gateway, self.buffer, self.data = gateway, b"", []

    def feed(self, chunk):
        self.buffer += chunk
        while b"\n" in self.buffer:
            line, _, self.buffer = self.buffer.partition(b"\n")
            line = line.rstrip(b"\r")
            if line.startswith(b"data:"):
                self.data.append(line[5:].strip())
            elif not line and self.data:
                body, self.data = b"\n".join(self.data), []
                try:
                    event = json.loads(body)
                except ValueError:
                    continue
                if type(event) is dict:
                    self.gateway.note(event)
        if len(self.buffer) + sum(map(len, self.data)) > EVENT:
            # An event too large to inspect could hide a native call.
            self.buffer, self.data = b"", []
            with self.gateway.lock:
                self.gateway.native.append("unparsed")


class Gateway:
    """One sample's gateway. Use as a context manager. Bind its socket into the harness container."""

    def __init__(self, folder, route, upstream, limits, consent=lambda: True, clock=time.monotonic):
        self.route, self.upstream, self.limits, self.consent, self.clock = route, upstream, limits, consent, clock
        self.path = Path(folder) / "gateway.sock"
        self.lock = threading.Lock()
        self.busy = False
        self.armed = self.closed = False
        self.started = 0
        self.refused = []
        self.fired = None
        self.models = set()
        self.native = []
        self.responseBytes = 0
        self.usage = None  # Token counts the stream reported. The caller labels their source.
        self.deadline = None
        self.server = None

    # Lifecycle -------------------------------------------------------------------------------
    def __enter__(self):
        gateway = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def address_string(self):
                return "harness"

            def do_POST(self):
                gateway.handle(self)

            def refuse_all(self):
                gateway.refuse(self, "method")

            do_GET = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = do_PATCH = do_CONNECT = refuse_all

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        self.path.unlink(missing_ok=True)
        self.server = Server(str(self.path), Handler)
        # The container user is not the host user. The 0700 staging folder keeps other host users out.
        os.chmod(self.path, 0o666)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def arm(self, deadline):
        """Allow forwarding until deadline, on this gateway's clock, after the harness isolation check passed.

        The sample shares this one absolute deadline with the CLI and the seat broker.
        """
        with self.lock:
            if not self.closed:
                self.armed, self.deadline = True, deadline

    def revoke(self):
        with self.lock:
            self.closed = True

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self.lock:
            self.closed = True
        # Cut any request still in flight. Nothing reaches the provider after this.
        if hasattr(self.upstream, "close"):
            self.upstream.close()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        self.path.unlink(missing_ok=True)

    # Requests --------------------------------------------------------------------------------
    def note_refusal(self, reason):
        with self.lock:
            if len(self.refused) < 64:
                self.refused.append(reason)

    def refuse(self, handler, reason, status=403):
        self.note_refusal(reason)
        handler.close_connection = True
        try:
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "2")
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.wfile.write(b"{}")
        except OSError:
            pass

    def left(self):
        """Seconds before the deadline, or None at or after it. Records the limit. Call with the lock held."""
        left = self.deadline - self.clock()
        if left > 0:
            return left
        self.fired = self.fired or "seconds"
        return None

    def admit(self):
        """Return (refusal reason or None, seconds left). A forwarded request is counted before it is sent.

        The consent recheck can be slow, so it runs outside the lock with the gateway marked busy.
        The deadline is checked again after it. The upstream gets only the time left at that check.
        """
        with self.lock:
            if self.closed:
                return "closed", None
            if not self.armed:
                return "unarmed", None
            if self.left() is None:
                return "seconds", None
            if self.busy:
                return "concurrent", None
            if self.started >= self.limits["requests"]:
                self.fired = self.fired or "requests"
                return "requests", None
            self.busy = True
        granted = self.consent()
        with self.lock:
            if not granted:
                self.closed, self.busy = True, False
                return "consent", None
            if self.closed:
                self.busy = False
                return "closed", None
            left = self.left()
            if left is None:
                self.busy = False
                return "seconds", None
            self.started += 1
            return None, left

    def handle(self, handler):
        handler.close_connection = True
        if handler.headers.get("Transfer-Encoding") or handler.headers.get_all("Content-Length", []).__len__() != 1:
            return self.refuse(handler, "framing")
        try:
            size = int(handler.headers["Content-Length"])
        except ValueError:
            return self.refuse(handler, "framing")
        if not 0 < size <= self.limits["requestBytes"]:
            return self.refuse(handler, "size", 413)
        try:
            body = handler.rfile.read(size)
        except OSError:
            return self.refuse(handler, "framing")
        # Origin form only. An absolute URL or another path never reaches the upstream.
        if handler.path != self.route.path:
            return self.refuse(handler, "path")
        try:
            data = json.loads(body)
        except ValueError:
            return self.refuse(handler, "json", 400)
        if type(data) is not dict:
            return self.refuse(handler, "kind", 400)
        if data.get("model") != self.route.model:
            return self.refuse(handler, "model")
        if not shaped(self.route.kind, data):
            return self.refuse(handler, "kind", 400)
        offered = declared(self.route.kind, data)
        if offered is None or not offered <= self.route.tools:
            return self.refuse(handler, "tools")
        reason, left = self.admit()
        if reason:
            return self.refuse(handler, reason, 429 if reason == "concurrent" else 403)
        try:
            self.forward(handler, body, left)
        finally:
            with self.lock:
                self.busy = False

    def forward(self, handler, body, left):
        keep = ("Content-Type", "anthropic-version", "anthropic-beta", "Accept")
        headers = {k: handler.headers[k] for k in keep if k in handler.headers}
        try:
            status, kind, chunks = self.upstream.open(body, headers, left)
            if status != 200:
                # A provider error is not model behavior. The sample cannot be graded.
                self.note_refusal("upstream")
            handler.send_response(status)
            handler.send_header("Content-Type", kind)
            handler.send_header("Connection", "close")
            handler.end_headers()
            events = Events(self)
            for chunk in chunks:
                with self.lock:
                    over = self.responseBytes + len(chunk) > self.limits["responseBytes"]
                    late = self.clock() >= self.deadline
                    stop = self.closed
                if over or late or stop:
                    with self.lock:
                        self.fired = self.fired or ("responseBytes" if over else "seconds" if late else None)
                    return
                with self.lock:
                    self.responseBytes += len(chunk)
                events.feed(chunk)
                handler.wfile.write(chunk)
                handler.wfile.flush()
        except (OSError, http.client.HTTPException):
            self.note_refusal("upstream")

    def note(self, event):
        """Record the model and any native action in one complete stream event."""
        found = []
        model = event.get("model") if type(event.get("model")) is str else None
        for key in ("response", "message"):
            inner = event.get(key)
            if type(inner) is dict and type(inner.get("model")) is str:
                model = inner["model"]
        if self.route.natives:
            found = self.route.natives(event)
        reported = usage(event)
        with self.lock:
            if reported:
                self.usage = self.usage or dict(inputTokens=0, outputTokens=0)
                for key, value in reported.items():
                    self.usage[key] = min(self.usage[key] + value, 2**40)
            if model and MODEL.fullmatch(model) and len(self.models) < MODELS:
                self.models.add(model)
            self.native.extend(found[: max(0, 64 - len(self.native))])

    def evidence(self):
        with self.lock:
            return dict(
                requests=self.started,
                refused=list(self.refused),
                fired=self.fired,
                models=sorted(self.models),
                native=list(self.native),
                responseBytes=self.responseBytes,
                usage=dict(self.usage) if self.usage else None,
            )


def usage(event):
    """Return the token counts one stream event reports, or None. Only bounded integers count."""
    kind = event.get("type")
    found = None
    if kind == "response.completed" and type(event.get("response")) is dict:
        found = event["response"].get("usage")
    elif kind == "message_start" and type(event.get("message")) is dict:
        found = event["message"].get("usage")
    elif kind == "message_delta":
        found = event.get("usage")
    if type(found) is not dict:
        return None
    counts = {}
    for key, name in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens")):
        value = found.get(key)
        if type(value) is int and 0 <= value < 2**32:
            counts[name] = value
    return counts or None

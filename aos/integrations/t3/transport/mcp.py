"""Bounded HTTP exchanges. A worker owns its socket until the caller accepts it."""
import http.client
import aos
import json
import re
import socket
import threading
import time
import uuid
from urllib.parse import urlsplit, urlencode

from aos.sdk import SendUncertain
from . import T3Error, ThreadNotFound, identifier, TIMEOUT, left
from ..settings import local

VERSION = "2025-06-18"
WORKERS = threading.BoundedSemaphore(4)
PROTOCOL = "T3 MCP protocol error"


class HTTPError(T3Error):
    def __init__(self, status):
        self.status = status
        super().__init__({401: "T3 MCP unauthorized", 403: "T3 MCP access denied"}.get(status, PROTOCOL))


class UncertainToolError(SendUncertain):
    """A tool answered but dispatch cannot be excluded."""


class ToolError(T3Error):
    pass


def decode(response, request_id):
    if response.status >= 300:
        raise HTTPError(response.status)
    if response.status in (202, 204) or response.length == 0:
        return {}
    if response.getheader("Content-Type", "").startswith("text/event-stream"):
        event = []
        for raw in response:
            line = raw.decode().rstrip("\r\n")
            if line.startswith("data:"):
                event.append(line[5:].lstrip())
            if not line and event:
                value = json.loads("\n".join(event))
                event.clear()
                if value.get("id") == request_id:
                    return value
        raise T3Error(PROTOCOL)
    value = json.loads(response.read())
    if not isinstance(value, dict) or request_id and value.get("id") != request_id:
        raise T3Error(PROTOCOL)
    return value


def exchange(url, deadline, *, data=None, token=None, headers=None, form=False,
             connection=None, send=False, keep=False):
    endpoint = urlsplit(url)
    payload = None
    fields = dict(headers or {})
    if data is not None:
        fields["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        payload = (urlencode(data) if form else json.dumps(data)).encode()
    if token:
        fields["Authorization"] = "Bearer " + token
    if connection is None:
        cls = http.client.HTTPSConnection if endpoint.scheme == "https" else http.client.HTTPConnection
        connection = cls(endpoint.hostname, endpoint.port)
    connection.auto_open = False
    gate = threading.Lock()
    connect_until = min(deadline, time.monotonic() + (.5 if local(endpoint.hostname) else 3))
    connected = threading.Event()
    cancelled = dispatched = False
    result = None
    failure = T3Error("T3 MCP unreachable")

    def run():
        nonlocal result, failure, dispatched
        try:
            if connection.sock is None:
                connection.timeout = left(connect_until)
                connection.connect()
                left(connect_until)
            connected.set()
            connection.sock.settimeout(left(deadline))
            with gate:
                if cancelled:
                    return
                left(deadline)
                dispatched = True
            connection.request("POST" if payload is not None else "GET", endpoint.path or "/", payload, fields)
            response = connection.getresponse()
            value = decode(response, (data or {}).get("id"))
            reusable = keep and response.isclosed() and connection.sock is not None
            result = value, response.getheader("Mcp-Session-Id"), connection if reusable else None
        except HTTPError as exc:
            failure = HTTPError(exc.status)
        except T3Error as exc:
            failure = T3Error(str(exc))
        except TimeoutError:
            failure = T3Error(TIMEOUT)
        except OSError:
            failure = T3Error("T3 MCP unreachable")
        except Exception:
            failure = T3Error(PROTOCOL)
        finally:
            connected.set()
            if cancelled or not result or not result[2]:
                connection.close()
            WORKERS.release()

    if not WORKERS.acquire(False):
        connection.close()
        raise T3Error("T3 MCP busy")
    worker = threading.Thread(target=run, daemon=True)
    try:
        worker.start()
    except RuntimeError:
        WORKERS.release()
        connection.close()
        raise T3Error("T3 MCP busy") from None
    if connected.wait(max(0, connect_until - time.monotonic())):
        worker.join(max(0, deadline - time.monotonic()))
    if worker.is_alive():
        with gate:
            cancelled = True
        sock = connection.sock
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        failure = T3Error(TIMEOUT)
    elif result:
        return result
    if send and dispatched and getattr(failure, "status", None) not in (401, 403):
        raise SendUncertain("T3 MCP send uncertain")
    raise failure


# pingdotgg/t3code 51da271, apps/server/src/mcp/threadAccess.ts:135-149,201,260
LINK_HINT = (" Thread ids belong to one environment: for a thread on a linked one, find it with "
             "`t3_environment_links` and pass its `environmentId` to a tool that takes one.")
LIMIT = (" For linked calls, this limit is also capped by the link's approved access."
         " This call does not create an approval request. Have the user act directly in the"
         " target thread through an authorized client.")


# pingdotgg/t3code 2cc6823, apps/server/src/peer/PeerLinks.ts:896-931, PeerMcpClient.ts:98-108,195-199,339,
# PeerForwarding.ts:93-97 and mcp/threadAccess.ts:266. v0.1.18 has the same texts.
# Each of them comes before the tool runs on the other machine. Any other text leaves a send uncertain.
NO_LINK = re.compile(
    r"This environment is not linked to .+\. t3_environment_links lists the linked ones\."
    r"|The link to .+ expired\. Link it again with a new pairing code from .+\."
    r"|The link to .+ lost its credential\. Link it again\."
    r"|.+ runs a T3 Code version that cannot keep a linked agent's limits\. Update it, then link again\."
    r"|The linked environment no longer accepts this link\. It may have been revoked there; link it again\."
    r"|The linked environment has linked environments turned off, by its organization's policy or, "
    r"on an older version, in its Settings → Labs\."
    r"|Linked environments is turned off on this machine by its organization's policy, so no tool can act on "
    r"another machine\. Leave out environmentId to work here\.")
MODES = r"(?:approval-required|auto-accept-edits|auto|full-access)/(?:default|plan)"
LINK_ACCESS = (r" runs in " + MODES + r", above the environment link's approved [a-z-]+ access, not the caller's own mode\. "
               r"Link the environments again with broader access to allow this\. This call does not create an approval request\. "
               r"Have the user act directly in the target thread through an authorized client\.")
RETRY = r" The call did not run there\. Retry once in a moment; if it fails again, tell the user instead of retrying\."
NOT_RUN = re.compile(
    r".+ did not answer at .+\. It may be offline or asleep, or its address may have changed, and the call did not run there\. "
    r"Retrying right away rarely helps: go on with other work and try again later, or tell the user it is unreachable\."
    r"|The linked environment answered a reachability check, then did not start a session\. "
    r"It may be waking up or restarting\." + RETRY +
    r"|The linked environment's address answered HTTP [0-9]{3} instead of T3 Code\. That is usually a tunnel or proxy in front "
    r"of it reporting that T3 Code there is down, restarting, or took too long\." + RETRY)
# packages/contracts/src/orchestratorMcp.ts:738 in v0.1.18
DELIVERY = ("started", "queued", "steered", "restarted")


def link_failure(message, thread):
    """Raise if T3 proves that a call for a linked environment did not run there."""
    if NO_LINK.fullmatch(message):
        raise ToolError("no working T3 link to the other machine")
    if re.fullmatch(re.escape(f'Thread "{thread}"') + LINK_ACCESS, message):
        raise ToolError("T3 MCP access denied")
    if NOT_RUN.fullmatch(message):
        raise ToolError("T3 on the other machine did not answer")


def tool_failure(message, code, thread, send, linked=False):
    if linked:
        link_failure(message, thread)
    if send:
        miss = f"Thread {thread} was not found."
        if message in (miss, miss + LINK_HINT):
            raise ThreadNotFound("thread not found")
        if message in ("This credential cannot control threads.",
                       "This tool changes the environment, and this MCP client was approved for read-only access.",
                       "This MCP credential does not grant orchestration capabilities.") or re.fullmatch(
                re.escape(f'Thread "{thread}" runs in ') + MODES + ", above this caller's " +
                MODES + r" limit\." + re.escape(LIMIT), message):
            raise ToolError("T3 MCP access denied")
        raise UncertainToolError("T3 MCP send uncertain")
    if thread and (code == "thread_not_found" or message.startswith(f"Thread {thread} is no longer available")):
        raise ThreadNotFound("thread not found")
    raise ToolError(PROTOCOL)


class T3MCP:
    def __init__(self, credential):
        self.credential = credential
        self.connection = self.session = self.version = None
        self.lock = threading.Lock()

    def close(self):
        if self.connection:
            self.connection.close()
            self.connection = None

    def _post(self, method, params, deadline, send=False):
        headers = {"Accept": "application/json, text/event-stream"}
        data = dict(jsonrpc="2.0", method=method)
        if params is not None:
            data.update(id=uuid.uuid4().hex, params=params)
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
            if self.session:
                headers["Mcp-Session-Id"] = self.session
        connection, self.connection = self.connection, None
        reply, session, self.connection = exchange(
            self.credential["settings"]["url"], deadline, data=data, headers=headers,
            token=self.credential["token"], connection=connection, keep=True, send=send)
        if method == "initialize":
            self.session = session
        return reply

    def _initialize(self, deadline):
        params = dict(protocolVersion=VERSION, capabilities={}, clientInfo=dict(name="aos", version="0.10"))
        version = self._post("initialize", params, deadline)["result"]["protocolVersion"]
        if version not in (VERSION, "2025-11-25", "2025-03-26"):
            raise T3Error(PROTOCOL)
        self.version = version
        try:
            self._post("notifications/initialized", None, deadline)
        except Exception:
            self.version = None
            raise

    def call(self, name, arguments, deadline):
        if aos.trace and aos.trace.level == "trace":
            tool = name if name in ("t3_thread_list", "t3_thread_read", "t3_thread_send") else "other"
            return aos.trace.measure("t3", self._call, name, arguments, deadline, tool=tool)
        return self._call(name, arguments, deadline)

    def _call(self, name, arguments, deadline):
        send = name == "t3_thread_send"
        if not self.lock.acquire(timeout=left(deadline)):
            raise T3Error(TIMEOUT)
        try:
            for attempt in range(2):
                if not self.version:
                    self._initialize(deadline)
                try:
                    reply = self._post("tools/call", dict(name=name, arguments=arguments), deadline, send)
                    break
                except HTTPError as exc:
                    if send or attempt or exc.status != 404:
                        raise
                    self.version = self.session = None
            return self._result(reply, arguments.get("threadId"), send, "environmentId" in arguments)
        except (KeyError, TypeError, AttributeError, RecursionError):
            raise T3Error(PROTOCOL) from None
        finally:
            self.lock.release()

    @staticmethod
    def _result(reply, thread, send, linked=False):
        try:
            result = reply.get("result", {})
            content = result.get("structuredContent")
            text = next((c["text"] for c in result.get("content", []) if c.get("type") == "text"), "")
            if content is None and text:
                try:
                    content = json.loads(text)
                except ValueError:
                    content = {}
            if result.get("isError") or "error" in reply:
                error = reply.get("error") or content or {}
                error = error.get("error", error)
                tool_failure(error.get("message", text), error.get("code"), thread, send, linked)
            if not isinstance(content, dict) or not content:
                raise TypeError
            if send and (content.get("threadId") != thread or content.get("delivery") not in DELIVERY
                         or not all(isinstance(content.get(key), str) and content[key] for key in ("messageId", "runId"))):
                # Without the receipt of this message, nobody knows what T3 did.
                raise TypeError
            return content
        except (KeyError, AttributeError, TypeError, RecursionError):
            if send:
                raise SendUncertain("T3 MCP send uncertain") from None
            raise T3Error(PROTOCOL) from None

    def thread_status(self, thread, timeout, environment=None):
        args = dict(threadId=identifier(thread), limit=1, maxCharsPerItem=1)
        if environment:
            args["environmentId"] = identifier(environment)
        state = self.call("t3_thread_read", args, time.monotonic()+timeout).get("thread")
        if not isinstance(state, dict):
            raise T3Error(PROTOCOL)
        return state

    def thread_list(self, project, timeout):
        deadline = time.monotonic()+timeout
        args = dict(projectId=identifier(project), limit=100)
        rows, seen = [], set()
        for page in range(10):
            try:
                result = self.call("t3_thread_list", args, deadline)
            except T3Error:
                if page and time.monotonic() >= deadline:
                    break
                raise
            if not isinstance(result.get("threads"), list):
                raise T3Error(PROTOCOL)
            rows.extend(result["threads"])
            cursor = result.get("nextCursor")
            if not cursor:
                break
            if isinstance(cursor, str):
                identifier(cursor)
            elif type(cursor) is not int or cursor < 0:
                raise T3Error(PROTOCOL)
            if cursor in seen:
                break
            seen.add(cursor)
            args["cursor"] = cursor
        return rows

    def thread_send(self, thread, text, timeout, until=float("inf"), environment=None):
        args = dict(threadId=identifier(thread), message=text, mode="queue", clientRequestId=uuid.uuid4().hex)
        if environment:
            args["environmentId"] = identifier(environment)
        self.call("t3_thread_send", args, min(until, time.monotonic()+timeout))


def load_client(root, metadata, previous):
    from .. import auth
    if previous and auth.fingerprint(previous.credential["token"]) == metadata["fingerprint"]:
        return previous
    entry = auth.load_secret(root)["current"]
    if auth.fingerprint(entry["token"]) != metadata["fingerprint"]:
        raise T3Error("T3 unavailable")
    return T3MCP(entry)

"""Choose each read independently. Only preflight may change a wake's route."""
from functools import cached_property
import time
lazy import shutil
from aos.sdk import SendUncertain
from . import T3Error, ThreadNotFound, left
lazy from .. import settings
lazy from .t3_cli import T3CLI
lazy from .. import health, auth
lazy from . import mcp

INVALID = (ValueError, KeyError, OSError, AttributeError, TypeError, IndexError)


class AutoTransport:
    def __init__(self, root, project):
        self.root, self.project = root, project
        self.client = self.denied = None
        self.woke = self.missing = False

    @cached_property
    def cli(self):
        return T3CLI()

    def inspect(self):
        cfg = settings.machine(self.root)
        if self.project == "off" or not cfg["enabled"]:
            return cfg, {}, "off"
        data = auth.load_metadata(self.root)
        entry = data["current"]
        if not entry or entry["settings"] != settings.identity(cfg):
            reason = "settings"
        elif data["state"]["credential"] != "ok":
            reason = "rejected"
        elif entry["expires_at"] <= time.time():
            reason = "expired"
        elif shutil.which("t3"):
            env = health.environment(self.root)
            reason = None if env == entry["environment_id"] else "environment" if env else "environment unknown"
        else:
            reason = "CLI missing" if entry["cli_present"] else None
        breaker = health.read(self.root).get("breaker", {})
        if reason in (None, "environment unknown") and breaker.get("open") and breaker["until"] > time.time():
            reason = breaker["reason"]
        return cfg, data, reason

    def eligible(self, wake):
        if self.project == "off":
            return None
        _, data, reason = self.inspect()
        if reason or wake and data["current"]["grant"] not in ("operate", "full"):
            return None
        return data["current"]

    def select(self, wake=False):
        try:
            if not (entry := self.eligible(wake)):
                return None
            self.client = mcp.load_client(self.root, entry, self.client)
            return self.client
        except INVALID:
            return None

    def available(self, *, wake):
        # A wait turn only needs local metadata, never an MCP client.
        if shutil.which("t3"):
            return True
        try:
            if (self.root / auth.CURRENT).is_file() and self.eligible(wake):
                return True
        except INVALID:
            pass
        self.missing = True
        return False

    def health(self):
        if self.project == "off" and not self.missing:
            return []
        try:
            cfg, data, reason = self.inspect()
            lines = [] if reason == "off" else list(health.warnings(
                cfg, data, reason, shutil.which("t3"), self.woke, self.denied))
        except INVALID:
            lines = ["T3 MCP unavailable (invalid settings) · aos t3 status"]
        if self.missing and not shutil.which("t3"):
            lines.insert(0, "T3 CLI unavailable (t3 missing) · seat status unknown")
        return lines[:2]

    def maintain(self, deadline):
        if self.project != "off":
            try:
                auth.maintain(self.root, deadline)
            except INVALID:
                pass

    def failed(self, client, exc, deadline):
        if isinstance(exc, (mcp.ToolError, mcp.UncertainToolError, ThreadNotFound)) or getattr(exc, "status", 0) == 403:
            return
        reason = str(exc).removeprefix("T3 MCP ")
        if getattr(exc, "status", 0) == 401:
            try:
                entry = auth.load_metadata(self.root)["current"]
                if entry["fingerprint"] != auth.fingerprint(client.credential["token"]):
                    return
                if entry["expires_at"] > time.time()+300:
                    reason = "sign-in rejected"
            except INVALID:
                return
        health.update(self.root, deadline, reason)

    def for_wake(self, deadline):
        self.woke = True
        self.denied = None
        return Route(self, self.select(True), deadline)

    def thread_status(self, thread, timeout):
        deadline = time.monotonic()+timeout
        return Route(self, self.select(), deadline, False).read("thread_status", thread, deadline)

    def thread_list(self, project, timeout):
        deadline = time.monotonic()+timeout
        return Route(self, self.select(), deadline, False).read("thread_list", project, deadline)


class Route:
    def __init__(self, owner, client, deadline, wake=True):
        self.owner, self.client, self.deadline = owner, client, deadline
        self.wake, self.sent = wake, False

    def thread_status(self, thread, timeout):
        return self.read("thread_status", thread, min(self.deadline, time.monotonic()+timeout))

    def read(self, method, arg, deadline):
        fallback = not self.sent and bool(shutil.which("t3"))
        # Leave a scheduling margin for worker cancellation and telemetry.
        end = min(time.monotonic()+2, deadline-2.52) if fallback else deadline
        if fallback and end-time.monotonic() < .5:
            self.client = None
        if self.client:
            for attempt in range(2):
                try:
                    result = getattr(self.client, method)(arg, left(end))
                    health.update(self.owner.root, end)
                    return result
                except ThreadNotFound:
                    if shutil.which("t3"):
                        try:
                            env = health.environment(self.owner.root, deadline, force=True)
                        except INVALID:
                            env = None
                        if env == self.client.credential["environment_id"]:
                            raise
                        health.update(self.owner.root, deadline, "environment confirmation failed")
                    raise T3Error("T3 unavailable") from None
                except mcp.ToolError:
                    raise
                except T3Error as exc:
                    if not attempt and getattr(exc, "status", None) == 401:
                        fresh = self.owner.select(self.wake)
                        if (fresh and fresh is not self.client and
                                fresh.credential["environment_id"] == self.client.credential["environment_id"]):
                            self.client = fresh
                            continue
                    self.owner.failed(self.client, exc, end)
                    if not fallback or deadline-time.monotonic() < 2.5:
                        raise
                    self.client = None
                    break
        if not shutil.which("t3"):
            self.owner.missing = True
            raise T3Error("T3 unavailable")
        return getattr(self.owner.cli, method)(arg, left(deadline))

    def thread_send(self, thread, text, timeout):
        self.sent = True
        end = min(self.deadline, time.monotonic()+timeout)
        if not self.client:
            try:
                return self.owner.cli.thread_send(thread, text, end - time.monotonic(), end)
            except T3Error as exc:
                if str(exc) == "t3 missing":
                    self.owner.missing = True
                raise
        try:
            self.client.thread_send(thread, text, left(end), end)
        except (T3Error, SendUncertain) as exc:
            self.owner.failed(self.client, exc, end)
            raise

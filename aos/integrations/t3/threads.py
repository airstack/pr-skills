"""T3 thread identity, evidence and wake routing."""
import os

from .registration import PARENT_RELATION, THREAD_ID
from .transport import T3Error, ThreadNotFound, identifier


def make_threads(settings, transport=None, machine=""):
    if machine and transport is None:
        from .transport.remote import RemoteTransport
        from aos.host.config import home

        transport = RemoteTransport(home(), machine, settings["project"]["id"])
    project = (settings or {}).get("runtime", {}).get("t3", {}).get("mcp", "auto")
    return Threads(project, transport)


class Threads:
    label = "T3"
    process_names = ("t3-code",)

    def __init__(self, project, transport, route=None):
        self.project = project
        self._transport = transport
        self.route = route

    @property
    def transport(self):
        if self._transport is None:
            from .transport.auto import AutoTransport
            from aos.host.config import home

            self._transport = AutoTransport(home() / "t3", self.project)
        return self._transport

    @staticmethod
    def is_child():
        return os.environ.get(PARENT_RELATION) == "child"

    @staticmethod
    def current_thread():
        thread = os.environ.get(THREAD_ID, "")
        return identifier(thread) if thread else ""

    @staticmethod
    def hint(thread):
        return f"wake with T3 tool t3_thread_send thread={thread}"

    @staticmethod
    def evidence(data, *, summary=False):
        if not isinstance(data, dict):
            raise T3Error("invalid T3 thread state")
        pending = data.get("pendingRequestCount", 0 if summary else None)
        if (
            not isinstance(data.get("settled"), bool)
            or not isinstance(data.get("status"), str)
            or not isinstance(data.get("archived", False if summary else None), bool)
            or type(pending) is not int or pending < 0
            or any(
                data.get(key) is not None and not isinstance(data[key], str)
                for key in ("activeRunId", "latestRunId", "settledAt")
            )
        ):
            raise T3Error("invalid T3 thread state")
        status = data["status"]
        if data.get("archived"):
            availability = "archived"
        elif pending > 0 or data.get("waitingForInput") is True or data.get("pendingQuestionRequestIds"):
            availability = "waiting"
        elif status == "waiting" or data.get("pendingBackgroundTasks") or data.get("blockedOnThreadWait"):
            availability = "paused"
        elif data.get("activeRunId") or status in ("preparing", "queued", "starting", "running"):
            availability = "working"
        elif data["settled"] and status in ("idle", "completed", "interrupted", "failed", "cancelled", "rolled_back"):
            availability = "dormant"
        elif data.get("snoozed") is True:
            availability = "paused"
        elif status in ("completed", "idle"):
            availability = "idle-unsettled"
        elif status == "cancelled":
            # A T3 restart cancels running and waiting turns. A user stop reports `interrupted`.
            availability = "cancelled"
        else:
            availability = "paused"
        launch = {}
        if data.get("model") and data.get("providerInstanceId"):
            from aos.core.dispatch import value
            launch["launch"] = {k: value(data[k]) for k in ("model", "providerInstanceId")}
        return dict(
            status=status, availability=availability, **launch,
            settled=data["settled"], settled_at=data.get("settledAt"),
            archived=data.get("archived", False), active_run=data.get("activeRunId"),
            latest_run=data.get("latestRunId"),
        )

    def using_mcp(self):
        select = getattr(self.transport, "select", None)
        return select is not None and select() is not None

    def summaries(self, project, timeout):
        result = {}
        for data in self.transport.thread_list(project, timeout):
            if isinstance(data, dict) and isinstance(key := data.get("threadId") or data.get("id"), str):
                try:
                    result[key] = self.evidence(data, summary=True)
                except ValueError:
                    result[key] = dict(error="invalid T3 thread state")
        return result

    def observe(self, thread, timeout=4):
        try:
            data = (self.route or self.transport).thread_status(thread, timeout)
        except ThreadNotFound:
            return dict(status="not found", availability="missing")
        state = self.evidence(data)
        if project := data.get("projectId"):
            state["project"] = identifier(project)
        return state

    @staticmethod
    def reason(state):
        return {
            "waiting": "waiting on a question in T3 · needs an operator answer",
            "archived": "thread archived · reassign its work",
            "missing": "thread not found · reassign its work",
            "paused": "thread paused",
            "idle-unsettled": "idle unsettled thread without confirmed harness exit after grace",
            "cancelled": "last turn cancelled · check the thread before resuming it",
            "working": "thread busy",
        }[state]

    def available(self, *, wake):
        check = getattr(self.transport, "available", None)
        return check is None or check(wake=wake)

    def health(self):
        return getattr(self.transport, "health", lambda: [])()

    def maintain(self, deadline):
        if maintain := getattr(self.transport, "maintain", None):
            maintain(deadline)

    def for_wake(self, deadline):
        if pin := getattr(self.transport, "for_wake", None):
            return Threads(self.project, self.transport, pin(deadline))
        return self

    def extend(self, deadline):
        """Move the limit of the fixed route. The route itself stays."""
        if self.route is not None:
            self.route.deadline = deadline

    def send(self, thread, message, timeout, *, alias):
        try:
            (self.route or self.transport).thread_send(thread, message, timeout)
        except T3Error as exc:
            if str(exc) == "T3 MCP access denied" and hasattr(self.transport, "denied"):
                self.transport.denied = alias
            raise

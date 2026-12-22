"""Routing defaults and closure policy supplied by the inbox plugin."""


class Policy:
    id = "inbox-policy"

    def register(self, registry):
        registry.routing_policy(self)

    answered = "answered"
    superseded = "superseded"
    deleted = "deleted"
    reply = "reply"
    supervisor = "director"
    scope_roles = {"board": supervisor, "lane": "coordinator"}
    assignment_role = "owner"
    urgent = {"direct", "mention", "answer", "reply-required", "directive", "stranded", "follow-ended", "pr-result"}

    listener_grace = 120
    runtime = {}

    @property
    def park_owner(self):
        return self.assignment_role if self.runtime.get("wake") != "off" else None

    def configure(self, project, machine, runtime=None):
        self.runtime = runtime or {}
        self.listener_grace = machine.get("listener_grace", 120)
        self.project = project
        self.open_days = machine.get("open_days", 30)
        self.sync_days = machine.get("sync_days", 30)
        self.obligation_days = machine.get("obligation_days", 30)
        if roles := project.get("routing"):
            self.scope_roles = {k: roles[k] for k in ("board", "lane")}
            self.assignment_role = roles["assignment"]
            self.supervisor = roles["board"]

    def reasons(self, kind, reason, accountable):
        yield (reason, "ack")
        if accountable and kind == "ask":
            yield ("reply-required", self.reply)

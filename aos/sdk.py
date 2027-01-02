"""Handlers may run several times after BUDGET rollback. Never perform side effects outside the transaction."""

from dataclasses import dataclass


from typing import TypedDict


class Facts(TypedDict, total=False):
    """Comments supply bot, collaborator, remote_id and author. State supplies state,
    optional merged and head, and endpoint times in Unix seconds.
    Reviews and checks supply state and head."""

    labels: list[str]
    bot: bool
    collaborator: bool
    remote_id: str
    author: str
    head: str | None
    merged: bool
    closed_at: float | None
    merged_at: float | None
    state: str


@dataclass(frozen=True)
class Destination:
    provider: str
    account: str
    target: str
    action: str
    purpose: str = "mirror"
    expected_author: str = "fixture"
    precondition: str = ""
    escape_mentions: bool = False
    machine_id: str = ""
    machine_name: str = ""
    repo_id: int = 0
    prefix: str = ""
    remote_id: str = ""


@dataclass(frozen=True)
class Attempt:
    operation: str
    number: int
    generation: int
    status: str
    sender: str
    intent: str
    until: float
    boot: str
    lease: int | None = None
    started: float = 0


@dataclass(frozen=True)
class Outcome:
    status: str
    proof: str = ""
    settled: bool = False
    observed_target: str = ""
    url: str = ""
    review_id: int | None = None
    observed_head: str = ""
    head: str = ""
    train: str = ""


@dataclass(frozen=True)
class Call:
    path: str
    project: str
    correlation: str
    seat: str = "system"
    generation: int = 1
    args: tuple = ()
    operator: bool = False
    override: bool = False
    dry_run: bool = False


@dataclass(frozen=True)
class ResultPlan:
    result: tuple = ()
    events: tuple = ()
    messages: tuple = ()
    publication: "Publication | None" = None
    scope: object = None
    foreground: object = None


@dataclass(frozen=True)
class Instance:
    machine: str
    process: str
    native: str = ""
    thread: str = ""
    child: bool = False
    agent: str = ""
    wake_hint: str = ""
    thread_provider: str = ""
    remote: bool = False  # On another machine than the database.

    @property
    def thread_route(self):
        return (self.thread_provider, self.thread) if self.thread else ()

    @property
    def key(self):
        import json

        return json.dumps(
            (self.machine, self.process, self.native, self.child, self.agent, self.thread_route)
        )

    @property
    def route(self):
        import json

        route = (
            "thread:" + json.dumps(self.thread_route)
            if self.thread
            else ("session:" + (f"{self.machine}/" if self.remote else "") + self.native if self.native else self.key)
        )
        if self.child or self.agent:
            return "child:" + json.dumps((route, self.native, self.agent))
        return route


@dataclass(frozen=True)
class Request:
    """Managed invocation. Parsing and external preparation precede the handler."""

    inspection: str | None = None
    takeover: str | None = None
    child: bool = False
    refresh_threads: bool = False
    protocol: str = ""
    prepare: object = None
    plan: ResultPlan | None = None


@dataclass(frozen=True)
class Publication:
    body: bytes
    destination: Destination | None
    subject: str
    previous: int
    expires: float
    files: tuple = ()


@dataclass(frozen=True)
class Source:
    provider: str
    repo: str
    repo_id: int
    topic: str
    account: str
    bots: tuple = ()
    host: str = ""
    machine: str = ""

    @property
    def key(self):
        return f"{self.provider}/{self.host}/{self.account}/{self.repo_id or self.repo}/{self.topic.split(':')[0]}/{self.number}"

    @property
    def number(self):
        return int(self.topic.rsplit("#", 1)[-1].rsplit(":", 1)[-1])


@dataclass(frozen=True)
class Observation:
    resource: str
    object: str
    version: str
    updated: str
    kind: str
    facts: Facts
    body: str = ""
    marker: dict | None = None
    created: float | None = None  # On the provider's clock. It is not part of the version.


@dataclass(frozen=True)
class Page:
    items: tuple
    cursor: dict
    coverage: str
    observed: float
    error: str = ""
    reconcile: tuple[str, float] | None = None
    clock: tuple[float, float] | None = None  # A provider time and the local boot clock at its receipt.


class SendUncertain(ValueError):
    """The provider may have dispatched the send. Verify without retrying."""


class WakeUncertain(ValueError):
    """Dispatch was possible and no new run was verified."""


class WakeBudgetExpired(TimeoutError):
    """The provider exhausted its budget before dispatching anything."""


class WakeNotReserved(ValueError):
    """The final reservation check stopped dispatch."""

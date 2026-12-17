"""References are local to the enrolled repository. Every assignment names its intent."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Wire
from aos.core.types import Head, Number

Numbers = Annotated[tuple[Number, ...], msgspec.Meta(max_length=64)]
Branch = Annotated[
    str,
    msgspec.Meta(min_length=1, max_length=255, pattern=r"^[^\s\x00-\x1f]+(?![\s\S])"),
]
Terminal = Literal["build", "review", "land"]
Phase = Literal["reserved", "dispatched", "released"]


class Signals(Wire):
    ci: Literal["EXPECTED", "ERROR", "FAILURE", "PENDING", "SUCCESS"] | None
    mergeable: Literal["UNKNOWN", "MERGEABLE", "CONFLICTING"]
    decision: Literal["APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED"] | None
    signoff: bool
    discussion: Name


class Observe(Wire):
    pr: Number
    branch: Branch
    issues: Numbers
    head: Head
    state: Literal["open", "closed", "merged"]
    generation: Number
    signals: Signals | None = None


class PullRequest(Wire):
    pr: Number


class Observed(Wire):
    pr: Number
    generation: Number


class Admit(Wire):
    kind: Literal["director", "queue", "item", "merge", "status"]
    issues: Numbers = ()
    prs: Numbers = ()


class Admission(Wire):
    action: Literal["start", "refer", "back", "stop", "merge", "status"]
    root: Name | None


class Refer(Wire):
    request: Name
    reference: Name
    issues: Numbers = ()
    prs: Numbers = ()


class Referral(Wire):
    request: Name


class Referred(Wire):
    root: Name
    request: Name
    reference: Name
    issues: Numbers
    prs: Numbers
    received: bool


class Status(Wire):
    owner: Name


class Intent(Status):
    request: Name


class Reserve(Intent):
    terminal: Terminal
    issues: Numbers = ()
    prs: Numbers = ()


class Promote(Intent):
    prs: Annotated[Numbers, msgspec.Meta(min_length=1)]


class Expand(Intent):
    issues: Annotated[Numbers, msgspec.Meta(min_length=1)]
    prs: Numbers = ()


class Bind(Intent):
    pr: Number
    branch: Branch
    issues: Numbers = ()


class Assignment(Intent):
    supervisor: Name
    root: Name
    lane: Name | None
    terminal: Terminal
    phase: Phase
    issues: Numbers
    prs: Numbers


class Empty(Wire):
    pass


class ThreadPage(Wire):
    pr: Number
    first: Name
    cursor: str
    threads: dict[str, bool]


class Sweep(Wire):
    seen: list[Number] = msgspec.field(default_factory=list)
    after: str | None = None
    rotation: int = 0
    gaps: list[Number] = msgspec.field(default_factory=list)
    issues: list[Number] = msgspec.field(default_factory=list)
    inventory: bool = True
    page: ThreadPage | None = None


class Snapshot(Wire):
    generation: int
    prs: list[Number]
    gaps: list[Number] = msgspec.field(default_factory=list)
    incomplete: bool = False
    sweep: Sweep | None = None


class Sync(Wire):
    started_ms: Number
    source: Name
    generation: Number
    rows: tuple[Observe, ...]
    sweep: Sweep | None = None


class Synced(Wire):
    generation: Number
    open: int
    changed: int
    gaps: list[Number] = msgspec.field(default_factory=list)
    incomplete: bool = False

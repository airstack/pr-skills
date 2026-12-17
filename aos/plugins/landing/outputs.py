"""Public data returned by the landing operations."""

from typing import Literal

from aos.core.api import Name, Wire
from aos.core.types import Head, Number
from aos.plugins.rounds.contracts import Branch, RepositoryID


class Enqueued(Wire):
    pr: Number
    root: Name


class Granted(Wire):
    generation: Number
    duration_ms: Number


class Renewed(Wire):
    generation: Number
    renewals: Number
    remaining_ms: Number


class Begun(Wire):
    pr: Number
    generation: Number
    phase: Literal["uncertain"]


class Reconciled(Wire):
    pr: Number
    outcome: Literal["merged", "open"]
    generation: Number


class Status(Wire):
    pr: Number
    phase: Literal["idle", "queued", "claimed", "uncertain", "landed", "expired"]
    generation: int
    plan: Name | None
    remaining_ms: int
    renewals: int


class Withdrawn(Wire):
    pr: Number
    phase: Literal["withdrawn"]


class Publication(Wire):
    pr: Number
    generation: Number
    remaining_ms: Number
    effect: Name | None
    target: Branch
    repository_id: RepositoryID
    head: Head
    merge_sha: Head | None = None
    open_issues: tuple[Number, ...] = ()


class Observed(Wire):
    verified: bool


class Validated(Wire):
    gate_key: Name
    expires_ms: Number | None


class Candidate(Wire):
    pr: Number
    head: Head
    plan: Name | None
    issue: Number


class Ineligible(Wire):
    pr: Number
    reason: str


class Selection(Wire):
    phase: Literal[
        "idle",
        "busy",
        "expired",
        "uncertain",
        "ready",
        "offered",
        "other",
        "reselect",
        "stale",
    ]
    generation: int
    batch: tuple[Candidate, ...]
    ticket: Number | None
    remaining_ms: int
    incident: Number | None
    revision: int
    ineligible: tuple[Ineligible, ...] = ()


class Incident(Wire):
    issue: Number | None
    revision: Number


class Released(Wire):
    pr: Number
    generation: Number
    phase: Literal["released"]


class Reminded(Wire):
    reminded: bool

"""Offline requests. The observer supplies destination evidence at reconciliation."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Rev, Wire
from aos.core.types import Head, Number
from aos.plugins.rounds.contracts import Branch, Evidence, Hash, RepositoryID

Limit = Annotated[int, msgspec.Meta(ge=1, le=32)]


class Empty(Wire):
    pass


class Select(Wire):
    limit: Limit = 1


class Inspect(Select):
    policy: Hash | None = None
    target: Branch | None = None


class Incident(Wire):
    issue: Number
    after_revision: Rev
    active: bool


class Enqueue(Wire):
    pr: Number
    head: Head
    issue: Number
    plan: Name | None = None
    evidence: Evidence | None = None
    after: Annotated[tuple[Number, ...], msgspec.Meta(max_length=32)] = ()


class Claim(Wire):
    pr: Number
    head: Head
    merger: Name
    execution: Name
    after_generation: Rev = 0
    plan: Name | None = None
    evidence: Evidence | None = None
    ticket: Number | None = None
    limit: Limit = 1


class Release(Wire):
    pr: Number
    head: Head
    generation: Number


class Advance(Wire):
    pr: Number
    head: Head
    generation: Number
    merge_sha: Head
    next_pr: Number
    next_head: Head
    next_plan: Name
    evidence: Evidence
    target: Branch
    repository_id: RepositoryID


class Begin(Wire):
    pr: Number
    head: Head
    generation: Number
    plan: Name | None = None
    evidence: Evidence | None = None


class Renew(Begin, kw_only=True):
    after_renewal: Rev


class Reconcile(Wire):
    pr: Number
    head: Head
    generation: Number
    outcome: Literal["open", "merged", "unknown"]
    merge_sha: Head | None = None
    target: Branch | None = None
    repository_id: RepositoryID | None = None


class Observed(Wire):
    pr: Number
    head: Head
    generation: Number
    reply_sha: Head
    open_issues: tuple[Number, ...] | None
    target: Branch | None = None
    repository_id: RepositoryID | None = None
    merge_sha: Head | None = None


class Status(Wire):
    pr: Number


class Withdraw(Wire):
    pr: Number
    head: Head
    plan: Name


class ResolutionReceipt(Wire):
    comment: Number
    actor: Name
    login: Name
    body: Name


class PublicSignoff(Wire):
    owner: Name
    comment: Number
    login: Name
    body: Name
    gate_key: Name | None = None
    receipts: tuple[ResolutionReceipt, ...] = ()


class Publication(Wire):
    pr: Number
    head: Head
    generation: Number
    plan: Name
    evidence: Evidence
    signoff: PublicSignoff


class Validate(Wire):
    pr: Number
    head: Head
    plan: Name
    evidence: Evidence
    signoff: PublicSignoff


class GateAttempt(Validate):
    attempt: Name

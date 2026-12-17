"""Issue operations compose scheduler reservations and the shared effect journal."""

from typing import Literal

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.types import Head, Number
from aos.plugins import effects
from aos.plugins.scheduler import assignments, guard, readers, supervisors
from aos.plugins.scheduler.contracts import (
    Assignment,
    Bind,
    Branch,
    Intent,
    Reserve,
    Terminal,
)
from aos.plugins.scheduler.evidence import observation

from . import recovery


class Issue(Wire):
    issue: Number


class Claim(Issue):
    owner: Name
    request: Name
    terminal: Terminal
    pr: Number | None = None


class IntentForIssue(Issue):
    request: Name
    head: Head
    branch: Branch


class Link(IntentForIssue):
    pr: Number


class Draft(IntentForIssue):
    marker: Name
    fingerprint: Name


class Confirm(Draft):
    pr: Number


class Inspection(Issue):
    owner: Name | None
    linked: list[Number]
    pending: Name | None


class Attempt(Issue):
    phase: Literal["pending", "done"]
    effect: Name
    pr: Number | None


def inspect(ctx, p):
    marker = ctx.get(f"reservation/issue/{p.issue}") or {}
    owner = marker.get("owner")
    if owner:
        assignments.status(ctx, Intent(owner, "inspect"))
    elif ctx.actor.role not in ("operator", "director", "queue", "work-on-issue"):
        raise Refused("issue.outside_scope")
    return {
        "issue": p.issue,
        "owner": owner,
        "linked": ctx.get(f"scheduler/linked/{p.issue}") or [],
        "pending": ctx.get(f"issue/pending/{p.issue}"),
    }


def claim(ctx, p):
    if p.pr and p.issue not in observation(ctx, p.pr)["issues"]:
        raise Refused("issue.link_required")
    assignments.reserve(
        ctx,
        Reserve(p.owner, p.request, p.terminal, (p.issue,), (p.pr,) if p.pr else ()),
    )
    return assignments.dispatch(ctx, Intent(p.owner, p.request))


def assigned(ctx, p):
    work = assignments.existing(ctx, Intent(ctx.actor.seat, p.request), owner=True)
    if work["phase"] != "dispatched" or p.issue not in work["issues"]:
        raise Refused("issue.assignment_required")
    return work


def link(ctx, p):
    work = assigned(ctx, p)
    row = observation(ctx, p.pr)
    if (
        row["head"] != p.head
        or row["branch"] != p.branch
        or p.issue not in row["issues"]
        or set(row["issues"]) - set(work["issues"])
    ):
        raise Refused("issue.link_changed")
    return assignments.bind(
        ctx, Bind(work["owner"], p.request, p.pr, p.branch, (p.issue,))
    )


def attempt(row):
    return {
        "issue": row["issue"],
        "phase": row["phase"],
        "effect": row["effect"]["key"],
        "pr": row["pr"],
    }


def prior(ctx, p):
    row = ctx.get("issue/draft/" + p.marker)
    if row and (
        row["owner"] != ctx.actor.seat
        or row["request"] != p.request
        or row["issue"] != p.issue
        or row["fingerprint"] != p.fingerprint
        or row["head"] != p.head
        or row["branch"] != p.branch
    ):
        raise Refused("issue.intent_reused")
    return row


def prepare(ctx, p):
    work = assigned(ctx, p)
    row = prior(ctx, p)
    if row:
        return attempt(row)
    guard(ctx, work["owner"], issue=p.issue, action="post")
    pending = f"issue/pending/{p.issue}"
    if (
        ctx.get(pending)
        or ctx.get(f"effects/issue/{p.issue}")
        or ctx.get(f"scheduler/linked/{p.issue}")
    ):
        raise Refused("issue.reconcile_first")
    effect = effects.prepare(
        ctx,
        effects.Prepare(
            kind="draft",
            target=p.marker,
            revision=p.head,
            fingerprint=p.fingerprint,
            issue=p.issue,
            lane=work["lane"],
        ),
    )
    row = {
        "issue": p.issue,
        "request": p.request,
        "owner": ctx.actor.seat,
        "head": p.head,
        "branch": p.branch,
        "phase": "pending",
        "pr": None,
        "effect": effect,
        "fingerprint": p.fingerprint,
    }
    ctx.put("issue/draft/" + p.marker, row)
    ctx.put(pending, p.marker)
    return attempt(row)


def confirm(ctx, p):
    row = prior(ctx, p)
    pending = f"issue/pending/{p.issue}"
    if not row or row["phase"] != "pending" or ctx.get(pending) != p.marker:
        raise Refused("issue.pending_required")
    link(ctx, p)
    effect = row["effect"]
    effects.reconcile(
        ctx,
        effects.Resolve(
            key=effect["key"],
            attempt=effect["attempt"],
            outcome="done",
            evidence=f"{p.marker}/{p.pr}/{p.head}",
        ),
    )
    row = {**row, "phase": "done", "pr": p.pr}
    ctx.put("issue/draft/" + p.marker, row)
    ctx.delete(pending)
    return attempt(row)


operations = (
    *recovery.operations,
    Operation(
        "issue.inspect",
        Issue,
        inspect,
        readers,
        "issue.claim.inspected",
        Inspection,
        kind="read",
    ),
    Operation(
        "issue.claim",
        Claim,
        claim,
        supervisors,
        "issue.claim.dispatched",
        Assignment,
        internal=True,
        replay="resource",
    ),
    Operation(
        "issue.link",
        Link,
        link,
        ("owner",),
        "issue.claim.linked",
        Assignment,
        internal=True,
        replay="resource",
    ),
    Operation(
        "issue.prepare",
        Draft,
        prepare,
        ("owner",),
        "issue.draft.prepared",
        Attempt,
        internal=True,
        replay="resource",
    ),
    Operation(
        "issue.confirm",
        Confirm,
        confirm,
        ("owner",),
        "issue.draft.confirmed",
        Attempt,
        internal=True,
        replay="resource",
    ),
)

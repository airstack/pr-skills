"""Assigned seats prepare feedback once and reconcile by verified destination ID."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Head, Number
from aos.plugins import effects
from aos.plugins.rounds.contracts import Disposition, Evidence
from aos.plugins.rounds.evidence import normalized
from aos.plugins.rounds.rules import _matching, verify_current
from aos.plugins.scheduler import guard
from aos.plugins.scheduler.signals import notify

from .signature import remember

Action = Literal[
    "round-start",
    "verdict",
    "finding",
    "finding-ack",
    "review-release",
    "hold",
    "hold-clear",
    "reopen",
]
SKILLS = {"owner": "pr-owner", "ruler": "pr-ruler", "implementer": "pr-implementer"}
ALLOWED = {
    "owner": {
        "round-start",
        "verdict",
        "finding",
        "finding-ack",
        "review-release",
        "reopen",
    },
    "ruler": {"finding", "reopen"},
    "implementer": {"hold", "hold-clear", "finding-ack", "reopen"},
}


class Witness(Wire):
    comment: Number
    login: Name
    body: Name


class Feedback(Wire):
    action: Action
    intent: Name
    pr: Number
    head: Head
    login: Name
    body: Name
    plan: Name | None = None
    verdict: Disposition | None = None
    evidence: Evidence | None = None
    sources: Annotated[tuple[Witness, ...], msgspec.Meta(max_length=32)] = ()


class Confirm(Feedback, kw_only=True):
    comment: Number


class Receipt(Wire):
    phase: Literal["new", "attempting", "confirmed"]
    comment: Number | None = None


def key(ctx, p):
    return "tag/feedback/" + digest([p.pr, ctx.actor.seat, p.intent])


def fingerprint(p):
    return digest(
        [p.pr, p.head, p.action, p.login, p.body, p.plan, p.verdict, p.sources]
    )


def status(ctx, p):
    row = ctx.get(key(ctx, p))
    if not row:
        return {"phase": "new"}
    if row["fingerprint"] != fingerprint(p):
        raise Refused("tag.conflicting_intent")
    return {"phase": row["phase"], "comment": row["comment"]}


def proof(ctx, pr, witness):
    row = ctx.get(f"tag/comment/{pr}/{witness.comment}")
    if not row or row["body"] != witness.body or row["login"] != witness.login:
        raise Refused("tag.unverified_source")
    return row


def _scope(ctx, p):
    actor = ctx.actor
    if p.action not in ALLOWED.get(actor.role, ()):
        raise Refused("tag.role_denied")
    owner = (ctx.get(f"reservation/pr/{p.pr}") or {}).get("owner")
    if not owner:
        raise Refused("tag.assignment_required")
    work = guard(ctx, owner, pr=p.pr, write=False, action="post")
    if not work or (ctx.get(f"scheduler/pr/{p.pr}") or {}).get("head") != p.head:
        raise Refused("tag.stale_head")
    if (ctx.get("landing/lease") or {}).get("pr") == p.pr:
        raise Refused("tag.landing_active")
    seat = ctx.get("seat/" + actor.seat)
    if actor.role == "owner":
        valid = owner == actor.seat
    elif actor.role == "ruler":
        valid = seat.get("pr") == p.pr and seat.get("parent") in (
            owner,
            work["supervisor"],
            work["root"],
        )
    else:
        valid = seat.get("parent") == owner and (
            seat.get("pr") == p.pr or (not seat.get("pr") and work["prs"] == [p.pr])
        )
    if not valid:
        raise Refused("tag.outside_scope")
    return owner


def _verify(ctx, p, owner):
    if p.action == "round-start":
        if not p.plan or not p.evidence or p.verdict or p.sources:
            raise Refused("tag.invalid_round")
        review, _, policy = _matching(ctx, p.pr, p.head, p.plan)
        if (
            review["owner"] != owner
            or not review["classification"]
            or normalized(p.pr, p.evidence)[0] != policy["revision"]
        ):
            raise Refused("tag.round_mismatch")
    elif p.action == "verdict":
        if not p.plan or not p.verdict or not p.evidence:
            raise Refused("tag.verdict_required")
        review, _, policy = _matching(ctx, p.pr, p.head, p.plan)
        if (
            review["owner"] != owner
            or review["status"] != p.verdict
            or normalized(p.pr, p.evidence)[0] != policy["revision"]
        ):
            raise Refused("tag.verdict_mismatch")
        if p.verdict == "blocked":
            if not p.sources:
                raise Refused("tag.finding_required")
            for source in p.sources:
                found = proof(ctx, p.pr, source)
                if found["action"] != "finding" or found["head"] != p.head:
                    raise Refused("tag.finding_required")
            return
        verify_current(ctx, p.pr, p.head, p.plan, p.evidence, owner)
    elif p.plan or p.verdict or p.evidence:
        raise Refused("tag.unexpected_verdict")
    if p.action == "finding-ack":
        if not p.sources or len({s.comment for s in p.sources}) != len(p.sources):
            raise Refused("tag.finding_required")
        for source in p.sources:
            found = proof(ctx, p.pr, source)
            if (
                found["action"] != "finding"
                or found["actor"] == ctx.actor.seat
                or found["identity"] == ctx.get("seat/" + ctx.actor.seat)["identity"]
            ):
                raise Refused("tag.independent_ack_required")
    elif p.action == "hold-clear":
        if len(p.sources) != 1:
            raise Refused("tag.hold_required")
        found = proof(ctx, p.pr, p.sources[0])
        if (
            found["action"] != "hold"
            or found["actor"] != ctx.actor.seat
            or found["login"] != p.login
        ):
            raise Refused("tag.not_holder")
    elif p.sources:
        raise Refused("tag.unexpected_source")
    if p.action == "reopen" and not ctx.get(f"signoff/{p.pr}"):
        raise Refused("tag.no_signoff")


def _pending(p, actor):
    if p.action in ("hold", "hold-clear"):
        return [f"tag/hold/{p.pr}/{actor}"]
    if p.action == "finding-ack":
        return [f"tag/ack/{p.pr}/{s.comment}" for s in p.sources]
    return []


def prepare(ctx, p):
    current = status(ctx, p)
    if current["phase"] != "new":
        return current
    owner = _scope(ctx, p)
    _verify(ctx, p, owner)
    if p.action in {"round-start", "verdict"}:
        remember(ctx, p.pr, p.action)
    path = key(ctx, p)
    for index in _pending(p, ctx.actor.seat):
        existing = ctx.get(index)
        if p.action == "hold-clear":
            if existing != {"comment": p.sources[0].comment}:
                raise Refused("tag.hold_required")
        elif existing:
            raise Refused("tag.already_recorded")
        ctx.put(index, {"pending": path})
    effect = effects.prepare(
        ctx,
        effects.Prepare(
            kind="post",
            target=path,
            revision=p.head,
            fingerprint=fingerprint(p),
            pr=p.pr,
        ),
    )
    prior = ctx.get(f"signoff/{p.pr}") or {}
    ctx.put(
        path,
        {
            "owner": owner,
            "fingerprint": fingerprint(p),
            "phase": "attempting",
            "effect": effect,
            "identity": ctx.get("seat/" + ctx.actor.seat)["identity"],
            "signoff": prior.get("comment"),
            "comment": None,
        },
    )
    return {"phase": "attempting"}


def confirm(ctx, p):
    state = status(ctx, p)
    if state["phase"] == "new" or state.get("comment") not in (None, p.comment):
        raise Refused("tag.wrong_destination")
    if state["phase"] == "confirmed":
        return state
    path = key(ctx, p)
    pending = ctx.get(path)
    address = f"tag/comment/{p.pr}/{p.comment}"
    if ctx.get(address):
        raise Refused("tag.comment_reused")
    receipt = pending["effect"]
    effects.reconcile(
        ctx,
        effects.Resolve(
            key=receipt["key"],
            attempt=receipt["attempt"],
            outcome="done",
            evidence=str(p.comment),
        ),
    )
    ctx.put(
        address,
        {
            "actor": ctx.actor.seat,
            "identity": pending["identity"],
            "login": p.login,
            "action": p.action,
            "head": p.head,
            "body": p.body,
        },
    )
    for index in _pending(p, ctx.actor.seat):
        if ctx.get(index) != {"pending": path}:
            raise Refused("tag.intent_changed")
        if p.action == "hold-clear":
            ctx.delete(index)
        else:
            ctx.put(index, {"comment": p.comment})
    signoff = f"signoff/{p.pr}"
    if (
        p.action != "review-release"
        and pending["signoff"]
        and (ctx.get(signoff) or {}).get("comment") == pending["signoff"]
    ):
        old = ctx.get(signoff)
        ctx.put(
            f"tag/invalidated/{p.pr}", {"comment": old["comment"], "plan": old["plan"]}
        )
        ctx.delete(signoff)
        ctx.notify("seat/" + pending["owner"], "tag.signoff.invalidated", address)
    if p.action == "review-release":
        notify(ctx, p.pr, "pr.review-release", owner=pending["owner"])
    result = {"phase": "confirmed", "comment": p.comment}
    ctx.put(path, {"fingerprint": pending["fingerprint"], **result})
    return result


operations = (
    Operation(
        "tag.status",
        Feedback,
        status,
        tuple(SKILLS),
        "tag.feedback.inspected",
        Receipt,
        kind="read",
        internal=True,
    ),
    Operation(
        "tag.reserve",
        Feedback,
        prepare,
        tuple(SKILLS),
        "tag.feedback.reserved",
        Receipt,
        replay="resource",
        internal=True,
    ),
    Operation(
        "tag.record",
        Confirm,
        confirm,
        tuple(SKILLS),
        "tag.feedback.confirmed",
        Receipt,
        replay="resource",
        internal=True,
    ),
)

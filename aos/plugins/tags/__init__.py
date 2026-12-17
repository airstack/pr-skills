"""Record a public signoff only after exact review verification."""

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.types import Head, Number
from aos.plugins import effects
from aos.plugins.rounds.contracts import Evidence
from aos.plugins.rounds.rules import verify_current
from aos.plugins.scheduler.signals import notify

from . import feedback
from .signature import remember


class Signoff(Wire):
    pr: Number
    head: Head
    plan: Name
    evidence: Evidence
    login: Name
    body: Name
    after_comment: Number | None = None


class Published(Signoff, kw_only=True):
    comment: Number


class Status(Wire):
    phase: str
    comment: Number | None = None


def verify(ctx, p):
    verify_current(ctx, p.pr, p.head, p.plan, p.evidence, ctx.actor.seat)
    row = ctx.get(f"review/{p.pr}")
    if not row["classification"] or row["id"] != p.plan:
        raise Refused("tag.classified_plan_required")


def _key(p):
    base = f"tag/signoff/{p.pr}/{p.plan}"
    return f"{base}/{p.after_comment}" if p.after_comment else base


def prepare(ctx, p):
    verify(ctx, p)
    key = _key(p)
    prior = ctx.get(key)
    if prior:
        if (
            prior["phase"] == "confirmed"
            and (ctx.get(f"signoff/{p.pr}") or {}).get("comment") != prior["comment"]
        ):
            raise Refused("tag.signoff_invalidated")
        if prior["body"] != p.body or prior["login"] != p.login:
            raise Refused("tag.conflicting_intent")
        return {"phase": prior["phase"], "comment": prior["comment"]}
    if p.after_comment and (
        ctx.get(f"signoff/{p.pr}")
        or ctx.get(f"tag/invalidated/{p.pr}")
        != {"plan": p.plan, "comment": p.after_comment}
    ):
        raise Refused("tag.wrong_prior_signoff")
    remember(ctx, p.pr, "signoff")
    effect = effects.prepare(
        ctx,
        effects.Prepare(
            kind="post",
            target=f"signoff/{p.pr}",
            revision=p.plan,
            pr=p.pr,
            fingerprint=p.body,
            intent=p.after_comment or 0,
        ),
    )
    ctx.put(
        key,
        {
            "body": p.body,
            "login": p.login,
            "effect": effect,
            "phase": "attempting",
            "comment": None,
        },
    )
    return {"phase": "attempting"}


def confirm(ctx, p):
    verify(ctx, p)
    key = _key(p)
    prior = ctx.get(key)
    if (
        not prior
        or prior["body"] != p.body
        or prior["login"] != p.login
        or prior["comment"] not in (None, p.comment)
    ):
        raise Refused("tag.wrong_destination")
    effect = prior["effect"]
    effects.reconcile(
        ctx,
        effects.Resolve(
            key=effect["key"],
            attempt=effect["attempt"],
            outcome="done",
            evidence=str(p.comment),
        ),
    )
    if not prior["comment"]:
        ctx.put(key, {**prior, "phase": "confirmed", "comment": p.comment})
        ctx.put(
            f"signoff/{p.pr}",
            {
                "owner": ctx.actor.seat,
                "head": p.head,
                "plan": p.plan,
                "comment": p.comment,
                "login": p.login,
                "body": p.body,
            },
        )
        notify(ctx, p.pr, "pr.signoff", owner=ctx.actor.seat)
    return {"phase": "confirmed", "comment": p.comment}


operations = (
    *feedback.operations,
    Operation(
        "tag.prepare",
        Signoff,
        prepare,
        ("owner",),
        "tag.signoff.prepared",
        Status,
        internal=True,
        replay="resource",
    ),
    Operation(
        "tag.confirm",
        Published,
        confirm,
        ("owner",),
        "tag.signoff.confirmed",
        Status,
        internal=True,
        replay="resource",
    ),
)

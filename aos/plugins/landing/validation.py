"""Verified local evidence expires and cannot follow a changed signoff or head."""

from uuid import uuid4

import msgspec

from aos.core.api import Refused
from aos.core.registry import digest
from aos.plugins.rounds.github import observation

from . import gates, preflight, rules
from .eligibility import eligible


def check_signoff(ctx, p):
    saved = ctx.get(f"signoff/{p.pr}") or {}
    current = {**msgspec.to_builtins(p.signoff), "head": p.head, "plan": p.plan}
    current.pop("gate_key")
    current.pop("receipts")
    for receipt in p.signoff.receipts:
        stored = ctx.get(f"tag/comment/{p.pr}/{receipt.comment}") or {}
        if stored.get("action") != "finding-ack" or any(
            stored.get(field) != getattr(receipt, field)
            for field in ("actor", "login", "body")
        ):
            raise Refused("landing.unverified_ack")
    if (
        any(saved.get(k) != v for k, v in current.items())
        or p.signoff.owner != ctx.get(f"landing/pr/{p.pr}")["owner"]
    ):
        raise Refused("landing.signoff_mismatch")


def _check(ctx, p):
    row = ctx.get(f"landing/pr/{p.pr}") or {}
    if not ctx.production or not ctx.provider or not p.signoff.gate_key:
        raise Refused("landing.no_gate_plan")
    if (
        row.get("phase") != "queued"
        or row.get("plan") != p.plan
        or row.get("head") != p.head
    ):
        raise Refused("landing.queue_mismatch")
    if (ctx.get(rules.LEASE) or {}).get("pr") == p.pr:
        raise Refused("landing.grant_active")
    eligible(ctx, p, row["owner"], row["issue"])
    check_signoff(ctx, p)


def preview(ctx, p):
    _check(ctx, p)
    return {"gate_key": p.signoff.gate_key, "expires_ms": None}


def start(ctx, p):
    result = preview(ctx, p)
    ctx.put(f"landing/check/{p.pr}", {"attempt": p.attempt})
    return result


def passed(ctx, p):
    _check(ctx, p)
    if (ctx.get(f"landing/check/{p.pr}") or {}).get("attempt") != p.attempt:
        raise Refused("landing.superseded_gate_attempt")
    value = {"gate_key": p.signoff.gate_key, "expires_ms": ctx.now_ms + 3_600_000}
    ctx.put(f"landing/check/{p.pr}", value)
    return value


def require(ctx, p):
    check_signoff(ctx, p)
    if p.signoff.gate_key:
        row = ctx.get(f"landing/check/{p.pr}") or {}
        if (
            row.get("gate_key") != p.signoff.gate_key
            or not 0 < row["expires_ms"] - ctx.now_ms <= 3_600_000
        ):
            raise Refused("landing.local_gate_evidence_required")
        ctx.valid_until_ms = min(
            ctx.valid_until_ms or row["expires_ms"], row["expires_ms"]
        )


def validate(authority, forge, root, pr, head, issues, plan, approve):
    def snapshot():
        view = observation(forge, pr, issues, head)
        job = {}
        signed = preflight.inspect(forge, pr, head, plan, view, details=job)
        return {
            "pr": pr,
            "head": head,
            "plan": plan,
            "evidence": view.evidence,
            "signoff": signed,
        }, job

    payload, job = snapshot()
    result = authority.provider_call("landing.check", payload)
    if result.exit_code:
        return result
    if not approve:
        return msgspec.structs.replace(result, data={**result.data, "preview": job})
    if approve != digest(job) or approve != result.data["gate_key"]:
        raise Refused("landing.gate_approval_changed")
    attempt = uuid4().hex
    began = authority.provider_call("landing.checking", {**payload, "attempt": attempt})
    if began.exit_code:
        return began
    gates.execute(root, job)
    fresh, new_job = snapshot()
    if new_job != job:
        raise Refused("landing.gate_approval_changed")
    return authority.provider_call("landing.checked", {**fresh, "attempt": attempt})

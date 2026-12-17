"""One-time merge preparation, an exact-head GitHub PUT, then independent verification."""

from time import monotonic

import msgspec

from aos.core.api import Refused
from aos.core.registry import digest
from aos.core.types import Head
from aos.plugins import effects
from aos.plugins.rounds.github import observation

from . import destination, preflight, rules, validation

# gh has a 15s hard timeout. Reserve an extra five seconds for process overhead.
BUDGET_MS = 20_000


def _authorize(ctx, p):
    from aos.plugins.threads import guard_merge

    if not ctx.production or not ctx.provider:
        raise Refused("landing.enrolled_provider_required")
    lease = rules._current(ctx, p)
    if lease["phase"] != "claimed" or (lease["merger"], lease["execution"]) != (
        ctx.actor.seat,
        ctx.actor.execution,
    ):
        raise Refused("landing.wrong_receiver")
    if (
        lease.get("reminded")
        or lease["plan"] != p.plan
        or not lease["granted_ms"] <= ctx.now_ms < lease["expires_ms"] - BUDGET_MS
    ):
        raise Refused("landing.insufficient_lease")
    root = rules._grant_parties(ctx, p, ctx.actor.seat, ctx.actor.execution)
    if root != lease["root"]:
        raise Refused("landing.wrong_root")
    if (
        lease.get("target") != p.evidence.target
        or lease.get("repository_id") != p.evidence.repository_id
        or p.evidence.repository_id != ctx.repository_id
    ):
        raise Refused("landing.destination_mismatch")
    guard_merge(ctx, p.pr, root, ctx.actor.seat)
    validation.require(ctx, p)
    if ctx.get(f"effects/pr/{p.pr}"):
        raise Refused("landing.unresolved_effect")
    if ctx.valid_until_ms - ctx.now_ms <= BUDGET_MS:
        raise Refused("landing.refresh_clearance")
    return lease


def preview(ctx, p):
    lease = _authorize(ctx, p)
    return {
        "pr": p.pr,
        "generation": p.generation,
        "target": lease["target"],
        "repository_id": lease["repository_id"],
        "head": p.head,
        "remaining_ms": min(lease["expires_ms"], ctx.valid_until_ms) - ctx.now_ms,
        "effect": None,
    }


def prepare(ctx, p):
    result = preview(ctx, p)
    rules.begin(ctx, p)
    ctx.valid_until_ms -= BUDGET_MS
    lease = ctx.get(rules.LEASE)
    record = effects.prepare(
        ctx,
        effects.Prepare(
            kind="merge",
            target=f"pr/{p.pr}",
            revision=p.head,
            fingerprint=digest(
                [p.plan, p.signoff, lease["repository_id"], lease["target"]]
            ),
            intent=p.generation,
            pr=p.pr,
        ),
    )
    ctx.put(
        rules.LEASE, {**lease, "effect": record["key"], "attempt": record["attempt"]}
    )
    return {**result, "effect": record["key"]}


def observed(ctx, p):
    """Preserve the merger's evidence. Only its supervisor may spend the grant."""
    lease = rules._current(ctx, p)
    if (
        not ctx.production
        or not ctx.provider
        or lease["phase"] != "uncertain"
        or not lease.get("effect")
        or (lease["merger"], lease["execution"])
        != (ctx.actor.seat, ctx.actor.execution)
        or lease.get("receipt")
        or lease.get("observed")
    ):
        raise Refused("landing.reconcile_required")
    facts = msgspec.to_builtins(p)
    verified = (
        p.repository_id == lease["repository_id"] == ctx.repository_id
        and p.target == lease["target"]
        and p.merge_sha == p.reply_sha
        and p.open_issues is not None
        and set(p.open_issues) <= set(lease["issues"])
    )
    if verified:
        facts.pop("reply_sha")
        facts["effect"] = lease["effect"]
        lease["receipt"] = facts
    else:
        lease["observed"] = facts
    ctx.put(rules.LEASE, lease)
    return {"verified": verified}


def merge(authority, forge, pr, head, issues, plan, generation, publish):
    view = observation(forge, pr, issues, head)
    signoff = preflight.inspect(forge, pr, head, plan, view)
    payload = {
        "pr": pr,
        "head": head,
        "evidence": view.evidence,
        "signoff": signoff,
        "plan": plan,
        "generation": generation,
    }
    started = monotonic()
    result = authority.provider_call(
        "landing.publish" if publish else "landing.preflight", payload
    )
    if not publish or result.code != "committed" or result.exit_code:
        return result
    if (monotonic() - started) * 1000 + BUDGET_MS >= result.data["remaining_ms"]:
        raise Refused("landing.expired_reconcile")
    path = f"repos/{forge.repo}/pulls/{pr}"
    # Exactly one call. Even an ambiguous response leaves an outstanding intent.
    try:
        reply = forge.api(
            path + "/merge", {"sha": head, "merge_method": "merge"}, method="PUT"
        )
        sha = msgspec.convert(reply["sha"], Head)
        if reply["merged"] is not True:
            raise OSError("unverified response")
        # A success reply still constrains reconciliation when a later
        # destination or issue read fails. Save the SHA alongside the intent.
        facts = {}
        opened = []
        try:
            facts = destination.inspect(forge, pr, head)
            if (
                facts.pop("outcome") != "merged"
                or facts["merge_sha"] != sha
                or facts["target"] != result.data["target"]
                or facts["repository_id"] != result.data["repository_id"]
            ):
                raise OSError("unverified destination")
            for issue in issues:
                row = forge.api(f"repos/{forge.repo}/issues/{issue}")
                if row["number"] != issue or row["state"] not in ("open", "closed"):
                    raise OSError("unverified issue")
                if row["state"] == "open":
                    opened.append(issue)
        except (KeyError, TypeError, OSError, Refused):
            opened = None
        receipt = authority.provider_call(
            "landing.observed",
            dict(
                facts,
                pr=pr,
                head=head,
                generation=generation,
                reply_sha=sha,
                open_issues=opened,
            ),
        )
        if receipt.exit_code or not receipt.data["verified"]:
            raise OSError("unverified publication")
    except (KeyError, ValueError, TypeError, OSError, Refused) as exc:
        raise OSError(
            "Merge outcome requires reconciliation. Stop the merger and run aos pr landing reconcile."
        ) from exc
    return msgspec.structs.replace(
        receipt,
        code="merged_pending_reconciliation",
        data={**result.data, "merge_sha": sha, "open_issues": opened},
    )

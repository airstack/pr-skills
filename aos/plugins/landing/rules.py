"""Plan one PR at a time. Expiry stops the holder but never proves a merge failed."""

from aos.core.api import Context, Refused
from aos.core.identity import check_frozen
from aos.plugins.protocol import require
from aos.plugins.rounds.rules import require_provider

from . import selection
from .eligibility import active_seat, check_queue, eligible
from .inputs import Begin, Claim, Enqueue, Reconcile, Renew, Select

LEASE = "landing/lease"
DURATION_MS = 60_000


def enqueue(ctx: Context, request: Enqueue) -> dict:
    pr, head, owner = request.pr, request.head, ctx.actor.seat
    key = f"landing/pr/{pr}"
    row = ctx.get(key)
    if row and row["phase"] == "landed":
        raise Refused("landing.already_landed")
    if (ctx.get(LEASE) or {}).get("pr") == pr:
        raise Refused("landing.busy")
    root = eligible(ctx, request, owner, request.issue)
    if row and (
        row["owner"] != owner or row["root"] != root or row["issue"] != request.issue
    ):
        raise Refused("landing.queue_mismatch")
    value = {
        "phase": "queued",
        "head": head,
        "issue": request.issue,
        "plan": (ctx.get(f"review/{pr}") or {}).get("id"),
        "owner": owner,
        "root": root,
        "after": sorted(request.after),
    }
    if row == value:
        return {"pr": pr, "root": root}
    selection.add(ctx, pr, request.after)
    ctx.put(key, value)
    ctx.notify(f"seat/{root}", "landing.queued", f"pr/{pr}")
    return {"pr": pr, "root": root}


def _grant_parties(
    ctx: Context, request: Claim | Begin, merger: str, execution: str
) -> str:
    if ctx.actor.role == "merger":
        require(ctx)
    row = ctx.get(f"landing/pr/{request.pr}") or {}
    if row.get("phase") != "queued" or row.get("head") != request.head:
        raise Refused("landing.not_queued")
    root = eligible(ctx, request, row["owner"], row["issue"])
    if row["plan"] != (ctx.get(f"review/{request.pr}") or {}).get("id"):
        raise Refused("landing.queue_stale")
    check_queue(ctx, request.pr, row)
    child = active_seat(ctx, merger, "merger")
    if any(
        (ctx.get(f"control/seat/{merger}{suffix}") or {}).get("active")
        for suffix in ("", "/merge")
    ):
        raise Refused("seat_held")
    if (
        root != row["root"]
        or child["parent"] != root
        or child["execution"] != execution
    ):
        raise Refused("landing.wrong_receiver")
    return root


def claim(ctx: Context, request: Claim) -> dict:
    prior = ctx.get(LEASE) or {}
    if prior.get("pr") is not None:
        raise Refused("landing.busy")
    if (
        prior.get("generation", 0) != request.after_generation
        or request.after_generation >= 2**63 - 1
    ):
        raise Refused("landing.stale_generation")
    root = _grant_parties(ctx, request, request.merger, request.execution)
    if root != ctx.actor.seat:
        raise Refused("landing.wrong_root")
    selected = selection.ready(ctx, Select(request.limit))
    if (
        selected["phase"] not in ("ready", "offered")
        or selected["batch"][0]["pr"] != request.pr
    ):
        raise Refused("landing.not_next")
    if selected["ticket"] != request.ticket:
        raise Refused("landing.stale_offer")
    if request.ticket:
        until = ctx.now_ms + selected["remaining_ms"]
        ctx.valid_until_ms = min(ctx.valid_until_ms or until, until)
        ctx.delete(selection.OFFER)
    generation = request.after_generation + 1
    expires = ctx.now_ms + DURATION_MS
    ctx.valid_until_ms = min(ctx.valid_until_ms or expires, expires)
    ctx.put(
        LEASE,
        {
            "phase": "claimed",
            "batch": selected["batch"],
            "root_execution": ctx.actor.execution,
            "generation": generation,
            "root": root,
            "pr": request.pr,
            "head": request.head,
            "merger": request.merger,
            "execution": request.execution,
            "expires_ms": expires,
            "granted_ms": ctx.now_ms,
            "renewals": 0,
            "plan": request.plan,
            "target": request.evidence.target if request.evidence else None,
            "repository_id": request.evidence.repository_id
            if request.evidence
            else None,
            "issues": sorted(request.evidence.issues) if request.evidence else [],
        },
    )
    ctx.notify(f"seat/{request.merger}", "landing.granted", f"pr/{request.pr}")
    return {"generation": generation, "duration_ms": DURATION_MS}


def _current(ctx: Context, request: Begin | Reconcile) -> dict:
    lease = ctx.get(LEASE) or {}
    if (lease.get("generation"), lease.get("pr"), lease.get("head")) != (
        request.generation,
        request.pr,
        request.head,
    ):
        raise Refused("landing.stale_grant")
    return lease


def _checked_grant(ctx: Context, request: Begin) -> dict:
    """Commit before the existing deadline even when staging an extension."""
    lease = _current(ctx, request)
    if lease["phase"] != "claimed" or lease.get("effect"):
        raise Refused("landing.reconcile_required")
    if (
        lease.get("reminded")
        or not lease["granted_ms"] <= ctx.now_ms < lease["expires_ms"]
    ):
        raise Refused("landing.expired")
    if (lease["merger"], lease["execution"]) != (ctx.actor.seat, ctx.actor.execution):
        raise Refused("landing.wrong_receiver")
    if request.plan != lease["plan"]:
        raise Refused("landing.stale_grant")
    ctx.valid_until_ms = min(
        ctx.valid_until_ms or lease["expires_ms"], lease["expires_ms"]
    )
    root = _grant_parties(ctx, request, ctx.actor.seat, ctx.actor.execution)
    if (
        root != lease["root"]
        or ctx.get("seat/" + root)["execution"] != lease["root_execution"]
    ):
        raise Refused("landing.wrong_root")
    return lease


def renew(ctx: Context, request: Renew) -> dict:
    """Restart a single window. Retrying the same counter cannot add time."""
    lease = _checked_grant(ctx, request)
    root, batch = selection.candidates(ctx, 1)
    if root != lease["root"] or not batch or batch[0]["pr"] != request.pr:
        raise Refused("landing.not_next")
    count = lease.get("renewals", 0)
    if request.after_renewal == count and count < 2**63 - 1:
        count += 1
        lease = {
            **lease,
            "renewals": count,
            "granted_ms": ctx.now_ms,
            "expires_ms": ctx.now_ms + DURATION_MS,
        }
        ctx.put(LEASE, lease)
    elif request.after_renewal != count - 1:
        raise Refused("landing.stale_renewal")
    return {
        "generation": lease["generation"],
        "renewals": count,
        "remaining_ms": lease["expires_ms"] - ctx.now_ms,
    }


def begin(ctx: Context, request: Begin) -> dict:
    """Persist an uncertain intent before any simulated attempt."""
    lease = _checked_grant(ctx, request)
    root = lease["root"]
    ctx.put(LEASE, {**lease, "phase": "uncertain"})
    ctx.notify(f"seat/{root}", "landing.reconcile", f"pr/{request.pr}")
    return {"pr": request.pr, "generation": request.generation, "phase": "uncertain"}


def _shutdown(ctx, lease):
    if ctx.actor.role != "operator" and ctx.actor.seat != lease["root"]:
        raise Refused("landing.wrong_root")
    merger = ctx.get(f"seat/{lease['merger']}") or {}
    if (
        merger.get("active") is not False
        or merger.get("execution") != lease["execution"]
    ):
        raise Refused("landing.shutdown_required")
    if ctx.production:
        stopped = ctx.get("execution/" + lease["execution"]) or {}
        if (
            stopped.get("active") is not False
            or not stopped.get("evidence")
            or stopped.get("seat") != lease["merger"]
        ):
            raise Refused("landing.shutdown_required")


def release(ctx, request):
    """A stopped merger that never started an effect cannot have changed the PR."""
    lease = _current(ctx, request)
    _shutdown(ctx, lease)
    if lease["phase"] != "claimed" or lease.get("effect"):
        raise Refused("landing.reconcile_required")
    ctx.put(LEASE, {"phase": "idle", "generation": request.generation})
    selection.notify_roots(ctx, "landing.available", LEASE)
    return {"pr": request.pr, "phase": "released", "generation": request.generation}


def reconcile(ctx, request):
    """Accept an observed destination result even if a hold arrived after begin."""
    require_provider(ctx)
    lease = _current(ctx, request)
    _shutdown(ctx, lease)
    result = _finish(ctx, request, lease)
    selection.notify_roots(ctx, "landing.available", LEASE)
    return result


def _finish(ctx, request, lease):
    merged = request.outcome == "merged"
    if request.outcome == "unknown" or merged != (request.merge_sha is not None):
        raise Refused("landing.evidence_required")
    if ctx.production and (
        not request.target
        or request.target != lease.get("target")
        or not request.repository_id
        or request.repository_id != lease.get("repository_id")
        or request.repository_id != ctx.repository_id
    ):
        raise Refused("landing.destination_mismatch")
    observed = lease.get("observed") or lease.get("receipt")
    if observed and (
        not merged
        or request.merge_sha != observed.get("reply_sha", observed["merge_sha"])
    ):
        raise Refused("landing.commit_mismatch")
    key = f"landing/pr/{request.pr}"
    row = ctx.get(key)
    if not row or row.get("head") != request.head or row.get("root") != lease["root"]:
        raise Refused("landing.queue_mismatch")
    if lease.get("effect"):
        from aos.plugins import effects

        if not merged and ctx.now_ms < lease["expires_ms"]:
            # A timed-out request may still be in flight at the destination.
            raise Refused("landing.wait_for_expiry")
        effects.reconcile(
            ctx,
            effects.Resolve(
                key=lease["effect"],
                attempt=lease["attempt"],
                outcome="done" if merged else "absent",
                evidence=request.merge_sha or request.head,
            ),
        )
    if merged:
        # Suppression belongs to this PR. A follow-up on the same issue is new work.
        ctx.put(
            key,
            {
                "phase": "landed",
                "landed_ms": ctx.now_ms,
                "target": request.target,
                "repository_id": request.repository_id,
                "head": request.head,
                "merge_sha": request.merge_sha,
                "root": row["root"],
                "owner": row["owner"],
            },
        )
    else:
        ctx.delete(key)
    selection.remove(ctx, request.pr)
    ctx.put(LEASE, {"phase": "idle", "generation": request.generation})
    ctx.notify(
        f"seat/{row['owner']}",
        "landing.landed" if merged else "landing.requeue",
        f"pr/{request.pr}",
    )
    return {
        "pr": request.pr,
        "outcome": request.outcome,
        "generation": request.generation,
    }


def status(ctx, request):
    """A read can discover a stuck grant, never obtain or extend one."""
    row = ctx.get(f"landing/pr/{request.pr}") or {}
    lease = ctx.get(LEASE) or {}
    selected = lease.get("pr") == request.pr
    if ctx.actor.role != "operator" and ctx.actor.seat not in (
        row.get("root"),
        row.get("owner"),
        lease.get("merger") if selected else None,
    ):
        raise Refused("landing.outside_scope")
    phase = lease["phase"] if selected else row.get("phase", "idle")
    remaining = 0
    if phase == "claimed":
        if (
            not lease.get("reminded")
            and lease["granted_ms"] <= ctx.now_ms < lease["expires_ms"]
        ):
            remaining = lease["expires_ms"] - ctx.now_ms
        else:
            phase = "expired"
    return {
        "pr": request.pr,
        "phase": phase,
        "generation": lease.get("generation", 0),
        "plan": row.get("plan"),
        "remaining_ms": remaining,
        "renewals": lease.get("renewals", 0) if selected else 0,
    }


def withdraw(ctx, request):
    """The queued owner or its supervisor may withdraw before a grant."""
    key = f"landing/pr/{request.pr}"
    row = ctx.get(key)
    if (
        not row
        or row.get("phase") != "queued"
        or row.get("head") != request.head
        or row.get("plan") != request.plan
    ):
        raise Refused("landing.queue_mismatch")
    if ctx.actor.seat not in (row["owner"], row["root"]):
        raise Refused("landing.outside_scope")
    check_frozen(ctx, row["owner"])
    if (ctx.get(LEASE) or {}).get("pr") == request.pr:
        raise Refused("landing.busy")
    ctx.delete(key)
    selection.remove(ctx, request.pr)
    if not (ctx.get(LEASE) or {}).get("pr"):
        selection.notify_roots(ctx, "landing.available", LEASE)
    ctx.notify("seat/" + row["owner"], "landing.withdrawn", f"pr/{request.pr}")
    return {"pr": request.pr, "phase": "withdrawn"}


def advance(ctx, request):
    """A confirmed merge can yield the next grant to the same running child."""
    require_provider(ctx)
    lease = _current(ctx, request)
    if (
        lease["root"] != ctx.actor.seat
        or lease["root_execution"] != ctx.actor.execution
    ):
        raise Refused("landing.wrong_root")
    if (
        lease["phase"] != "uncertain"
        or not lease.get("effect")
        or (ctx.production and not lease.get("receipt"))
    ):
        raise Refused("landing.confirmation_required")
    if not lease["granted_ms"] <= ctx.now_ms < lease["expires_ms"]:
        raise Refused("landing.expired")
    ctx.valid_until_ms = min(
        ctx.valid_until_ms or lease["expires_ms"], lease["expires_ms"]
    )
    tail = lease["batch"][1:]
    if not tail or (request.next_pr, request.next_head, request.next_plan) != (
        tail[0]["pr"],
        tail[0]["head"],
        tail[0]["plan"],
    ):
        raise Refused("landing.outside_batch")
    previous = Reconcile(
        request.pr,
        request.head,
        request.generation,
        "merged",
        request.merge_sha,
        request.target,
        request.repository_id,
    )
    _finish(ctx, previous, lease)
    result = claim(
        ctx,
        Claim(
            request.next_pr,
            request.next_head,
            lease["merger"],
            lease["execution"],
            request.generation,
            request.next_plan,
            request.evidence,
            limit=len(tail),
        ),
    )
    # Advancement may shrink, but never extend or reorder, the original batch.
    updated = ctx.get(LEASE)
    if updated["batch"] != tail[: len(updated["batch"])]:
        raise Refused("landing.batch_changed")
    return result

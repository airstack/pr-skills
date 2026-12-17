"""An ordered index of live requests. Offers confer no permission to merge."""

from aos.core.api import Refused
from aos.plugins import controls
from aos.plugins.scheduler.evidence import fresh

from .eligibility import INCIDENT, check_queue, eligible
from .inputs import Enqueue, Inspect

QUEUE = "landing/queue"
OFFER = "landing/offer"
# A relayed wake may already spend two minutes at each supervisor.
# This ticket reserves a turn only. It never extends a claimed merge lease.
OFFER_MS = 300_000


def add(ctx, pr, after):
    if len(after) != len(set(after)) or pr in after:
        raise Refused("landing.invalid_dependencies")
    todo, seen = list(after), set()
    while todo:
        dep = todo.pop()
        if dep == pr:
            raise Refused("landing.dependency_cycle")
        if dep not in seen:
            seen.add(dep)
            todo.extend((ctx.get(f"landing/pr/{dep}") or {}).get("after", ()))
    queue = ctx.get(QUEUE) or []
    if pr in queue:
        queue.remove(pr)
    ctx.put(QUEUE, [*queue, pr])
    cancel_offer(ctx, pr)


def cancel_offer(ctx, pr):
    if (ctx.get(OFFER) or {}).get("pr") == pr:
        ctx.delete(OFFER)


def remove(ctx, pr):
    queue = ctx.get(QUEUE) or []
    if pr in queue:
        queue.remove(pr)
        ctx.put(QUEUE, queue)
    cancel_offer(ctx, pr)
    # A dependency remains satisfied after retention discards the landed row.
    if (ctx.get(f"landing/pr/{pr}") or {}).get("phase") == "landed":
        for n in queue:
            key = f"landing/pr/{n}"
            row = ctx.get(key)
            if pr in row.get("after", ()):
                row["after"].remove(pr)
                ctx.put(key, row)
                ctx.notify("seat/" + row["root"], "landing.unblocked", key)


def incident(ctx, request):
    old = ctx.get(INCIDENT) or {}
    if old.get("revision", 0) != request.after_revision:
        raise Refused("landing.stale_incident")
    if request.active:
        if old.get("issue"):
            raise Refused("landing.incident_active")
    elif old.get("issue") != request.issue:
        raise Refused("landing.wrong_incident")
    row = {
        "issue": request.issue if request.active else None,
        "revision": request.after_revision + 1,
    }
    ctx.put(INCIDENT, row)
    for root in ctx.get("fleet/roots") or ():
        ctx.notify("seat/" + root, "landing.incident", INCIDENT)
    return row


def candidates(ctx, limit, skipped=None):

    root = None
    batch = []
    queued = ctx.get(QUEUE) or ()
    if queued:
        fresh(ctx)
    for pr in queued:
        row = ctx.get(f"landing/pr/{pr}")
        if not row or row["phase"] != "queued":
            raise Refused("landing.invalid_queue")
        try:
            check_queue(ctx, pr, row)
            owner = row["owner"]
            p = Enqueue(pr, row["head"], row["issue"], row["plan"])
            if eligible(ctx, p, owner, row["issue"], preview=True) != row["root"]:
                raise Refused("landing.wrong_root")
        except Refused as exc:
            if skipped is not None and (
                ctx.actor.seat == row["root"] or ctx.actor.role == "operator"
            ):
                skipped.append({"pr": pr, "reason": str(exc)})
            continue
        if root and root != row["root"]:
            break
        root = row["root"]
        batch.append({"pr": pr, **{key: row[key] for key in ("head", "plan", "issue")}})
        if len(batch) >= limit:
            break
    return root, batch


def current(ctx, offer, root, batch):
    return bool(
        batch
        and root == offer["root"]
        and offer["pr"] == batch[0]["pr"]
        and offer["execution"] == ctx.get("seat/" + root)["execution"]
        and 0 < offer["expires_ms"] - ctx.now_ms <= OFFER_MS
    )


def ready(ctx, request, *, offer_new=False):
    lease = ctx.get("landing/lease") or {}
    red = ctx.get(INCIDENT) or {}
    out = {
        "phase": "idle",
        "generation": lease.get("generation", 0),
        "batch": [],
        "ticket": None,
        "remaining_ms": 0,
        "incident": red.get("issue"),
        "revision": red.get("revision", 0),
    }
    if lease.get("pr"):
        own = (
            ctx.actor.seat in (lease["root"], lease["merger"])
            or ctx.actor.role == "operator"
        )
        out["phase"] = "busy"
        if own:
            remaining = lease["expires_ms"] - ctx.now_ms
            if lease["phase"] == "uncertain":
                out["phase"] = "uncertain"
                if ctx.now_ms >= lease["granted_ms"]:
                    out["remaining_ms"] = max(0, remaining)
            elif (
                lease.get("reminded")
                or remaining <= 0
                or ctx.now_ms < lease["granted_ms"]
            ):
                out["phase"] = "expired"
            else:
                out["remaining_ms"] = remaining
            out["batch"] = lease.get("batch", [])
        return out
    skipped = []
    root, batch = candidates(ctx, request.limit, skipped)
    if skipped:
        out["ineligible"] = skipped
    if isinstance(request, Inspect) and request.policy:
        if ctx.production and not ctx.provider:
            raise Refused("provider_required")
        affected = []
        for pr in ctx.get(QUEUE) or ():
            row = ctx.get(f"landing/pr/{pr}")
            if ctx.actor.seat != row["root"] and ctx.actor.role != "operator":
                continue
            body = (ctx.get(f"classification/{pr}") or {}).get("body", {})
            if body.get("target") != request.target:
                affected.append({"pr": pr, "reason": "landing.target_not_allowed"})
            elif body.get("policy") != request.policy:
                affected.append({"pr": pr, "reason": "review.policy_changed"})
        if affected:
            out["ineligible"] = skipped + affected
            # A diagnostic never promotes another PR ahead of the queue head.
            if any(item["pr"] == bad["pr"] for item in batch for bad in affected):
                return {**out, "phase": "stale"}
    offer = ctx.get(OFFER)
    if offer and not current(ctx, offer, root, batch):
        if not offer_new:
            return {**out, "phase": "reselect"}
        if ctx.now_ms >= offer["expires_ms"] and root == offer["root"]:
            # Only rotate a silent root before a grant. A claim never expires into an offer.
            queue = ctx.get(QUEUE) or []
            queue.sort(key=lambda pr: ctx.get(f"landing/pr/{pr}")["root"] == root)
            ctx.put(QUEUE, queue)
            skipped.clear()
            root, batch = candidates(ctx, request.limit, skipped)
            if skipped:
                out["ineligible"] = skipped
        ctx.delete(OFFER)
        offer = None
    if not root:
        return out
    if offer_new and not offer:
        ticket = (ctx.get("landing/ticket") or 0) + 1
        ctx.put("landing/ticket", ticket)
        offer = {
            "ticket": ticket,
            "root": root,
            "execution": ctx.get("seat/" + root)["execution"],
            "pr": batch[0]["pr"],
            "expires_ms": ctx.now_ms + OFFER_MS,
        }
        ctx.put(OFFER, offer)
        ctx.notify("seat/" + root, "landing.offered", OFFER)
    if root != ctx.actor.seat and ctx.actor.role != "operator":
        return {**out, "phase": "other"}
    if offer:
        return {
            **out,
            "phase": "offered",
            "ticket": offer["ticket"],
            "remaining_ms": offer["expires_ms"] - ctx.now_ms,
            "batch": batch,
        }
    return {**out, "phase": "ready", "batch": batch}


def select(ctx, request):
    controls.guard(ctx, action="merge")
    return ready(ctx, request, offer_new=True)


def notify_roots(ctx, reason, subject):
    roots = {ctx.get(f"landing/pr/{pr}")["root"] for pr in ctx.get(QUEUE) or ()}
    for root in roots:
        ctx.notify("seat/" + root, reason, subject)


def remind(ctx, _request):
    """A worker may send one hint per expiry. It cannot choose the next root."""
    lease = ctx.get("landing/lease") or {}
    if lease.get("pr"):
        if (
            lease["phase"] == "claimed"
            and ctx.now_ms >= lease["expires_ms"]
            and not lease.get("reminded")
        ):
            ctx.put("landing/lease", {**lease, "reminded": True})
            ctx.notify("seat/" + lease["root"], "landing.expired", "landing/lease")
            return {"reminded": True}
    else:
        offer = ctx.get(OFFER)
        if offer and ctx.now_ms >= offer["expires_ms"] and not offer.get("reminded"):
            ctx.put(OFFER, {**offer, "reminded": True})
            notify_roots(ctx, "landing.reselect", OFFER)
            return {"reminded": True}
    return {"reminded": False}

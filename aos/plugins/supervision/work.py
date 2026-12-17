"""Derive current work from live assignments, bounded child indexes and dependencies."""

from aos.core.delivery import held_subject, paused
from aos.plugins.scheduler.evidence import recent

from .facts import FACT
from .timers import target


def decisions(ctx, seats, work, blocked):
    for did in {key for sid in seats for key in ctx.get("decisions/open/" + sid) or {}}:
        item = ctx.get("decision/" + did) or {}
        if (
            not item
            or item.get("status") in ("closed", "superseded")
            or held_subject(ctx, "decision/" + did)
        ):
            continue
        ruler = seats.get(item.get("ruler")) or {}
        pr = item.get("pr")
        current = ctx.get(f"scheduler/pr/{pr}") if pr else {}
        valid = (
            item.get("status") == "pending"
            and ctx.now_ms < item.get("deadline_ms", 0)
            and ruler
            and ruler.get("execution") == item.get("execution")
            and (
                not pr
                or (
                    current
                    and current.get("state") == "open"
                    and current.get("head") == item.get("head")
                )
            )
        )
        if valid:
            work.add(item["ruler"])
            if item.get("kind") == "ruling":
                blocked.add(item.get("owner"))
        else:
            work.add(item.get("requester"))


def assignment(ctx, seats, task, work, blocked, source):
    owner = task["owner"]
    if task.get("phase") == "released":
        return
    prs = task.get("prs") or ()
    if any(held_subject(ctx, f"issue/{i}") for i in task.get("issues", ())):
        return
    if task.get("phase") == "reserved":
        work.add(task.get("supervisor"))
        return
    if task.get("phase") != "dispatched" or owner in blocked:
        return
    builders = [
        sid
        for sid in ctx.get("children/" + owner) or ()
        if seats.get(sid, {}).get("role") == "implementer"
    ]
    for pr in prs or (None,):
        if pr and held_subject(ctx, f"pr/{pr}"):
            continue
        observed = ctx.get(f"scheduler/pr/{pr}") or {} if pr else {}
        if observed.get("state") in ("merged", "closed"):
            continue
        landing = ctx.get(f"landing/pr/{pr}") or {} if pr else {}
        review = ctx.get(f"review/{pr}") or {} if pr else {}
        same = bool(
            review
            and review.get("head") == observed.get("head")
            and review.get("status") != "stale"
        )
        if same and review.get("waiting"):
            for sid in review["waiting"]:
                assigned = review.get("bindings", {}).get(sid) or {}
                reader = seats.get(sid)
                if reader and assigned.get("execution") == reader.get("execution"):
                    work.add(sid)
                else:
                    work.add(owner)
            continue
        ci_fresh = recent(source, pr, ctx.now_ms)
        ci = (observed.get("signals") or {}).get("ci")
        if landing.get("phase") == "queued" and landing.get("head") == observed.get(
            "head"
        ):
            if (ctx.get("landing/lease") or {}).get("pr"):
                continue
            if not (ci_fresh and ci in ("PENDING", "EXPECTED")) and not (
                ctx.get(f"control/pr/{pr}/merge") or {}
            ).get("active"):
                work.add(landing.get("root"))
            continue
        if same and review.get("status") in ("approved", "nonblocking"):
            if not (ci_fresh and ci in ("PENDING", "EXPECTED")):
                work.add(owner)
            continue
        if not same:
            building = {s for s in builders if seats[s].get("pr") in (None, pr)}
            if building:
                work.update(building)
                continue
        work.add(owner)


def runnable(ctx, seats):
    if paused(ctx, "fleet") or ctx.get("watch-mode/fleet"):
        return {}
    work, blocked = set(), set()
    decisions(ctx, seats, work, blocked)
    source = ctx.get("scheduler/source") or {}
    for sid, seat in seats.items():
        if ctx.get(FACT + "orders/seat/" + sid) or (
            seat["role"] == "coordinator"
            and seat.get("lane")
            and ctx.get(FACT + "orders/lane/" + seat["lane"])
        ):
            work.add(sid)
        if ctx.get("effects/seat/" + sid):
            work.add(sid)
        if seat["role"] == "owner":
            task = ctx.get("assignment/" + sid)
            if task and task.get("owner") == sid:
                assignment(ctx, seats, task, work, blocked, source)
    lease = ctx.get("landing/lease") or {}
    if lease.get("pr") and not held_subject(ctx, f"pr/{lease['pr']}"):
        holder = lease.get("merger")
        live_holder = (
            lease.get("phase") == "claimed"
            and lease.get("expires_ms", 0) > ctx.now_ms
            and holder in seats
        )
        work.add(holder if live_holder else lease.get("root"))
    active = {}
    for sid in work & seats.keys():
        held, chain = target(ctx, "seat/" + sid)
        if not held:
            active[sid] = chain
    return active

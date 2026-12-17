"""Authority derived from active bindings and the current supervisor chain."""

from .api import Actor, Caller, Refused
from .registry import digest

OPERATOR = Caller("operator", "local")


def ancestors(ctx, seat):
    """Walk from the seat to its root. A broken chain can never grant access."""
    seen = set()
    while seat:
        row = ctx.get("seat/" + seat)
        if not row or seat in seen:
            raise Refused("broken_supervision")
        seen.add(seat)
        yield row
        seat = row["parent"]


def actor_for(ctx, caller, operation=None):
    if caller == OPERATOR:
        return Actor("operator", "local", "operator")
    if operation == "handoff.bind":
        transfer = ctx.get("handoff/" + caller.seat) or {}
        if (
            transfer.get("phase") == "disabled"
            and transfer["successor"] == caller.execution
        ):
            # This grants access only to the claim check in handoff.bind.
            return Actor(caller.seat, caller.execution, "successor")
    seat = ctx.get("seat/" + caller.seat)
    if not seat or not seat["active"] or seat["execution"] != caller.execution:
        raise Refused("stale_execution")
    if any(not row["active"] for row in ancestors(ctx, caller.seat)):
        raise Refused("inactive_supervisor")
    if ctx.production:
        receiver = ctx.get("execution/" + caller.execution) or {}
        route = ctx.get("route/" + digest(seat["route"])) or {}
        if (
            not receiver.get("active")
            or receiver.get("seat") != caller.seat
            or receiver.get("route") != seat["route"]
            or not route.get("active")
            or route.get("seat") != caller.seat
            or route.get("execution") != caller.execution
        ):
            raise Refused("seat.receiver_mismatch")
    return Actor(caller.seat, caller.execution, seat["role"])


def check_frozen(ctx, seat):
    if not seat or seat == "operator":
        return
    if not ctx.get("seat/" + seat):
        return
    for row in ancestors(ctx, seat):
        if ctx.get("freeze/" + row["seat"]):
            raise Refused("handoff.frozen")


def guard(ctx, op, params):
    """Run before receipt lookup. Only reconciliation and inspection cross a freeze."""
    if (
        op.kind == "read"
        or op.name.startswith("handoff.")
        or op.name
        in {
            "effect.reconcile",
            "issue.recover",
            "effect.cancel",
            "landing.reconcile",
        }
    ):
        return
    if op.name in ("inbox.read", "inbox.ack"):
        item = ctx.get("handoff/" + ctx.actor.seat) or {}
        if (
            item.get("phase") in ("bound", "attested")
            and item["successor"] == ctx.actor.execution
        ):
            return
    check_frozen(ctx, ctx.actor.seat)
    if op.name.startswith("seat."):
        check_frozen(ctx, params.seat)
    if op.name.startswith(("control.", "inbox.")):
        # Outside supervisors can still publish restrictions and mail.
        return
    for field in ("owner", "merger", "reviewer", "implementer", "ruler"):
        seat = getattr(params, field, None)
        if isinstance(seat, str):
            check_frozen(ctx, seat)
    lane = getattr(params, "lane", None)
    if lane and ctx.get("freeze-lane/" + lane):
        raise Refused("handoff.frozen_lane")
    for kind in ("pr", "issue"):
        values = list(getattr(params, kind + "s", ()) or ())
        value = getattr(params, kind, None)
        if value:
            values.append(value)
        for target in values:
            reservation = ctx.get(f"reservation/{kind}/{target}") or {}
            check_frozen(ctx, reservation.get("owner"))
            if ctx.get(f"freeze-{kind}/{target}"):
                raise Refused("handoff.frozen_subject")


def check_scope(ctx, caller, scope):
    actor = actor_for(ctx, caller)
    check_frozen(ctx, actor.seat)
    if caller == OPERATOR or scope == "seat/" + actor.seat:
        return
    if actor.role == "coordinator":
        lane = ctx.get("seat/" + actor.seat)["lane"]
        if lane and scope == "lane/" + lane:
            return
    raise Refused("scope_denied")


def active_seats(ctx, *, require_active_chain=False):
    """Include active descendants of a temporarily disabled supervisor."""
    seen = set()
    todo = list(ctx.get("fleet/roots") or ())
    while todo:
        sid = todo.pop()
        if sid in seen:
            continue
        seen.add(sid)
        row = ctx.get("seat/" + sid) or {}
        if row.get("active"):
            yield row
        if row.get("active") or not require_active_chain:
            todo.extend(ctx.get("children/" + sid) or ())


def selectors(ctx, seat):
    """Resolve membership from the active chain, including the owner's tracked work."""
    result = {"fleet", "seat/" + seat}
    for row in ancestors(ctx, seat):
        if row.get("lane"):
            result.add("lane/" + row["lane"])
        assignment = ctx.get("assignment/" + row["seat"]) or {}
        for kind in ("pr", "issue"):
            if row.get(kind):
                result.add(f"{kind}/{row[kind]}")
            if assignment.get("phase") != "released":
                result.update(f"{kind}/{n}" for n in assignment.get(kind + "s", ()))
    return result


def retired(ctx, seat):
    """A disabled or lost execution can still have a successor."""
    key = "seat/" + seat
    row = ctx.get(key)
    return not row or (
        not row["active"] and not row.get("lost") and not ctx.get("freeze/" + seat)
    )

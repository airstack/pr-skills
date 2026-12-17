"""Preview one declared repair. Applying it always reruns the same authorized planner."""

from .api import Refused
from .registry import digest


def preview(authority, request, ctx, result):
    # Preserve the complete read set, including absent rows.
    import msgspec

    document = msgspec.json.decode(msgspec.json.encode(request))
    # The bounded client preconditions need not repeat every internal read.
    plan = {
        "request": document,
        "pin": authority.state.pin,
        "resources": sorted(ctx.changes),
        "ranges": ctx.ranges,
        "snapshot": digest([ctx.seen, ctx.pending_checks]),
        "notifications": [list(wake) for wake in sorted(ctx.wakes)],
        "result": result,
    }
    return {**plan, "digest": digest(plan)}


def verify(plan, pin):
    if not isinstance(plan, dict) or set(plan) != {
        "request",
        "pin",
        "resources",
        "ranges",
        "snapshot",
        "notifications",
        "result",
        "digest",
    }:
        raise Refused("invalid_plan")
    if plan["pin"] != pin or plan["digest"] != digest(
        {k: v for k, v in plan.items() if k != "digest"}
    ):
        raise Refused("plan_changed")
    return plan["request"]

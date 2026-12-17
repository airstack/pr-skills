"""Advisory session boundaries. No file opens, callbacks or transcript storage."""

from aos.core.api import Refused
from aos.core.registry import digest


def observe(ctx, p):
    seat = ctx.get("seat/" + ctx.actor.seat)
    run = ctx.get("execution/" + ctx.actor.execution) or {}
    target = {"seat": ctx.actor.seat, "execution": ctx.actor.execution, "active": True}
    if (
        not seat
        or not seat.get("active")
        or seat["role"] == "reviewer"
        or not seat.get("routing_verified")
        or seat["execution"] != ctx.actor.execution
        or not run.get("active")
        or run["seat"] != ctx.actor.seat
        or run["route"] != seat["route"]
        or run.get("harness") != p.harness
        or not run.get("native")
        or digest(f"{p.harness}:{run['native']}") != p.session
        or not seat["route"].startswith((p.harness + ":", "t3:"))
        or ctx.get("route/" + digest(seat["route"])) != target
        or ctx.get("route/" + p.session) != target
    ):
        raise Refused("runtime.session_mismatch")
    key = "runtime/session/" + ctx.actor.seat
    row = ctx.get(key) or {}
    if row.get("execution") != ctx.actor.execution:
        row = {
            "execution": ctx.actor.execution,
            "harness": p.harness,
            "recover": False,
            "warned": False,
        }
    notice = "none"
    if p.event == "PreCompact":
        row["recover"] = True
    elif p.event in ("SessionStart", "PostCompact") and row["recover"]:
        row.update(recover=False, warned=False)
        row.pop("tokens", None)
        notice = "recover"
    elif p.event == "Stop" and p.harness == "claude" and p.tokens:
        row["tokens"] = p.tokens
        if p.tokens >= p.limits.compact_max:
            notice = "maximum"
        elif p.tokens >= p.limits.compact_at and not row["warned"]:
            notice = "compact"
        row["warned"] = p.tokens >= p.limits.compact_at
    if row != ctx.get(key):
        ctx.put(key, row)
    return {"notice": notice}

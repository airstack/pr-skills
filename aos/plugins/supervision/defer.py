"""A bounded per-execution wait suspends stall checks, never delivery."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.types import Number
from aos.plugins.seats import Role

from .facts import FACT

WAITS = "supervision/defer/"


class Resume(Wire):
    request: Name


class Defer(Resume):
    reason: Literal["approval", "dependency", "external"]
    minutes: Annotated[int, msgspec.Meta(ge=1, le=1440)]


class Expiry(Resume):
    until_ms: Number


def valid(ctx, row, sid, seat):
    return (
        seat
        and row["execution"] == seat["execution"]
        and row["until_ms"] > ctx.now_ms
        and row["progress"] == ctx.revision(FACT + "seat/" + sid)
    )


def defer(ctx, p):
    sid = ctx.actor.seat
    key = WAITS + sid
    old = ctx.get(key)
    if old and valid(ctx, old, sid, ctx.get("seat/" + sid)):
        raise Refused("supervision.already_waiting")
    result = {"request": p.request, "until_ms": ctx.now_ms + p.minutes * 60000}
    ctx.put(
        key,
        {
            **result,
            "execution": ctx.actor.execution,
            "reason": p.reason,
            "progress": ctx.revision(FACT + "seat/" + sid),
        },
    )
    return result


def resume(ctx, p):
    key = WAITS + ctx.actor.seat
    row = ctx.get(key) or {}
    if row.get("execution") != ctx.actor.execution or row.get("request") != p.request:
        raise Refused("supervision.wrong_wait")
    ctx.delete(key)
    return {"request": p.request}


def exclude(ctx, seats, active, write):
    count = 0
    for key, row in ctx.scan(WAITS).items():
        sid = key[len(WAITS) :]
        if valid(ctx, row, sid, seats.get(sid)):
            active.pop(sid, None)
            count += 1
        elif write:
            ctx.delete(key)
    return count


operations = (
    Operation(
        "supervision.defer",
        Defer,
        defer,
        Role.__args__,
        "supervision.wait.started",
        Expiry,
    ),
    Operation(
        "supervision.resume",
        Resume,
        resume,
        Role.__args__,
        "supervision.wait.ended",
        Resume,
    ),
)

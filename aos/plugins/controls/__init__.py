"""Explicit release by the holder or local operator."""

from typing import Literal

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.identity import active_seats, selectors
from aos.core.types import Number


class Control(Wire):
    token: Name
    pr: Number | None = None
    issue: Number | None = None
    lane: Name | None = None
    seat: Name | None = None
    action: Literal[
        "all", "commit", "push", "merge", "ready", "launch", "post", "update"
    ] = "all"


class HoldStatus(Wire):
    held: bool


def target(p):
    selectors = [
        f"{key}/{getattr(p, key)}"
        for key in ("pr", "issue", "lane", "seat")
        if getattr(p, key) is not None
    ]
    if len(selectors) > 1:
        raise Refused("control.one_scope_required")
    scope = selectors[0] if selectors else "fleet"
    return "control/" + scope + ("" if p.action == "all" else "/" + p.action)


def guard(ctx, pr=None, issue=None, lane=None, action="write"):
    seat = ctx.actor.seat
    current = ctx.get("seat/" + seat) or {}
    scopes = {"fleet", "seat/" + seat}
    if current.get("lane"):
        scopes.add("lane/" + current["lane"])
    for key, value in (("pr", pr), ("issue", issue), ("lane", lane)):
        if value is not None:
            scopes.add(f"{key}/{value}")
    check_scopes(ctx, scopes, action)


def check_scopes(ctx, scopes, action):
    for scope in sorted(scopes):
        for suffix in ("", "/" + action):
            if (ctx.get("control/" + scope + suffix) or {}).get("active"):
                raise Refused(
                    "fleet_paused"
                    if scope == "fleet"
                    else scope.split("/")[0] + "_held"
                )


def notify(ctx, p, reason, key):
    if not ctx.production:
        ctx.notify("fleet", reason, key)
        return
    for row in active_seats(ctx):
        seat = "seat/" + row["seat"]
        if (p.seat and row["seat"] != p.seat) or (p.lane and row.get("lane") != p.lane):
            continue
        if p.pr or p.issue:
            scope = f"pr/{p.pr}" if p.pr else f"issue/{p.issue}"
            owner = (ctx.get("reservation/" + scope) or {}).get("owner")
            if row["role"] not in ("director", "queue") and owner not in (
                row["seat"],
                row.get("parent"),
            ):
                continue
        ctx.notify(seat, reason, key)


def hold(ctx, p):
    key = target(p)
    if (ctx.get(key) or {}).get("active"):
        raise Refused("already_held")
    ctx.put(key, {"active": True, "token": p.token, "holder": ctx.actor.seat})
    notify(ctx, p, "control.held", key)
    return {"held": True}


def release(ctx, p):
    key = target(p)
    current = ctx.get(key)
    if not current or not current["active"] or current["token"] != p.token:
        raise Refused("wrong_hold")
    if current["holder"] != ctx.actor.seat and ctx.actor.role != "operator":
        raise Refused("not_holder")
    ctx.put(key, {**current, "active": False})
    notify(ctx, p, "control.released", key)
    return {"held": False}


def check(ctx, op, params, result):
    if op.name in ("seat.bind", "seat.continue"):
        # Run after planning so the resolved lane, assigned work and inherited
        # restrictions apply even when continuation supplies only execution IDs.
        scopes = selectors(ctx, params.seat)
        scopes.add("seat/" + ctx.actor.seat)
        for scope in list(scopes):
            if scope.startswith("pr/"):
                row = ctx.get("scheduler/" + scope) or {}
                scopes.update(f"issue/{number}" for number in row.get("issues", ()))
        check_scopes(ctx, scopes, "launch")
    else:
        guard(ctx, pr=params.pr)


operations = (
    Operation(
        "control.hold",
        Control,
        hold,
        ("operator", "director"),
        "control.hold.created",
        HoldStatus,
    ),
    Operation(
        "control.release",
        Control,
        release,
        ("operator", "director"),
        "control.hold.released",
        HoldStatus,
        repair=True,
    ),
)

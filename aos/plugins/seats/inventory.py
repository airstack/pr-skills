"""Supervisor-visible receiver states without disclosing delivery addresses."""

from typing import Literal

from aos.core.api import Name, Wire
from aos.core.identity import ancestors, selectors


class Filter(Wire):
    lane: Name | None = None
    retired: bool = False
    after: Name | None = None


class Receiver(Wire):
    seat: Name
    role: Name
    parent: Name | None
    lane: Name | None
    execution: Name
    state: Literal["active", "frozen", "lost", "retired"]
    ended_ms: int | None
    paused: dict[str, Name]
    request: Name | None


class Inventory(Wire):
    seats: list[Receiver]
    after: Name | None


def visible(ctx, p):
    # Walk only attached receivers on the normal path. Terminal seats are
    # detached from the tree, but keep their parent links for an explicit audit.
    operator = ctx.actor.role == "operator"
    if p.retired:
        for row in ctx.scan("seat/").values():
            if operator or any(
                r["seat"] == ctx.actor.seat for r in ancestors(ctx, row["seat"])
            ):
                yield row
        return
    todo = list(ctx.get("fleet/roots") or ()) if operator else [ctx.actor.seat]
    seen = set()
    while todo:
        sid = todo.pop()
        if sid in seen:
            continue
        seen.add(sid)
        row = ctx.get("seat/" + sid)
        if row:
            yield row
            todo.extend(ctx.get("children/" + sid) or ())


def describe(ctx, row):
    sid = row["seat"]
    run = ctx.get("execution/" + row["execution"]) or {}
    work = ctx.get("assignment/" + sid) or {}
    state = "active" if row["active"] else "retired"
    if row.get("lost"):
        state = "lost"
    if any(ctx.get("freeze/" + r["seat"]) for r in ancestors(ctx, sid)):
        state = "frozen"
    return {
        **{k: row[k] for k in ("seat", "role", "parent", "lane", "execution")},
        "state": state,
        "ended_ms": run.get("ended_ms"),
        "paused": {
            scope: control["token"]
            for scope in sorted(selectors(ctx, sid))
            if (control := ctx.get("control/" + scope)) and control["active"]
        },
        "request": work.get("request") if work.get("phase") != "released" else None,
    }


def public_inventory(data):
    """Expose registration and work without execution IDs or pause tokens."""
    return {
        "seats": [
            {
                **{k: row[k] for k in ("seat", "role", "parent", "lane", "state")},
                "paused": sorted(row["paused"]),
                "assigned": bool(row["request"]),
            }
            for row in data["seats"]
        ],
        "after": data["after"],
    }


def inventory(ctx, p):
    rows = sorted(
        (
            row
            for row in visible(ctx, p)
            if (not p.lane or row["lane"] == p.lane)
            and (not p.after or row["seat"] > p.after)
        ),
        key=lambda row: row["seat"],
    )
    return {
        "seats": [describe(ctx, row) for row in rows[:32]],
        "after": rows[31]["seat"] if len(rows) > 32 else None,
    }

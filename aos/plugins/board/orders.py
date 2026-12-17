"""Verified offline board observations. Never send a comment."""

from aos.core.api import Name, Operation, Refused, Rev, Wire
from aos.core.types import Number


class Accept(Wire):
    board: Number
    comment: Number
    lane: Name
    marker: Name | None = None


class Read(Wire):
    order: Name


class Accepted(Wire):
    order: Name


class Seen(Accepted):
    read: bool


def accept(ctx, p):
    if ctx.production:
        raise Refused("board.provider_required")
    return store_order(ctx, p)


def store_order(ctx, p):
    order = p.marker or f"comment-{p.board}-{p.comment}"
    key = "board/" + order
    existing = ctx.get(key)
    if existing:
        if existing["lane"] != p.lane:
            raise Refused("board.conflicting_target")
        return {"order": order}
    ctx.put(
        key, {"board": p.board, "comment": p.comment, "lane": p.lane, "read": False}
    )
    return {"order": order}


def notify(ctx, op, p, result):
    for key in list(ctx.changes):
        if key.startswith("board/"):
            row = ctx.get(key)
            if target := row.get("recipient"):
                ctx.notify("seat/" + target, "board.lane-report", key)
            else:
                ctx.notify("lane/" + row["lane"], "board.directive", key)


def addressed(ctx, row):
    if row.get("recipient"):
        return ctx.actor.seat == row["recipient"]
    return (
        ctx.actor.role == "coordinator"
        and row["lane"] == ctx.get("seat/" + ctx.actor.seat)["lane"]
    )


class Page(Wire):
    after: Rev = 0


class Entry(Accepted):
    board: Number
    comment: Number


class Entries(Wire):
    orders: list[Entry]
    more: bool


class Details(Entry):
    read: bool
    fingerprint: Name | None


def inbox(ctx, p):
    rows = [
        {
            "order": key.split("/", 1)[1],
            "board": row["board"],
            "comment": row["comment"],
        }
        for key, row in ctx.scan("board/").items()
        if not row["read"] and addressed(ctx, row) and row["comment"] > p.after
    ]
    rows.sort(key=lambda row: row["comment"])
    return {"orders": rows[:32], "more": len(rows) > 32}


def lookup(ctx, p):
    row = ctx.get("board/" + p.order)
    if not row or not addressed(ctx, row):
        raise Refused("board.wrong_lane")
    published = ctx.get("publication/" + row.get("marker", p.order)) or {}
    return {
        "order": p.order,
        "board": row["board"],
        "comment": row["comment"],
        "read": row["read"],
        "fingerprint": published.get("fingerprint"),
    }


def read(ctx, p):
    if ctx.production and not ctx.provider:
        raise Refused("board.provider_required")

    key = "board/" + p.order
    row = ctx.get(key)
    if not row or not addressed(ctx, row):
        raise Refused("board.wrong_lane")
    ctx.put(key, {**row, "read": True})
    return {"order": p.order, "read": True}


operations = (
    Operation(
        "board.inbox",
        Page,
        inbox,
        ("coordinator", "director"),
        "board.inbox.inspected",
        Entries,
        kind="read",
    ),
    Operation(
        "board.lookup",
        Read,
        lookup,
        ("coordinator", "director"),
        "board.order.inspected",
        Details,
        kind="read",
    ),
    Operation(
        "board.accept",
        Accept,
        accept,
        ("director",),
        "board.directive.accepted",
        Accepted,
    ),
    Operation(
        "board.read",
        Read,
        read,
        ("coordinator", "director"),
        "board.directive.read",
        Seen,
    ),
)

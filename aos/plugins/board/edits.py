"""Fence edits and terminal reports with the same reservation used during rotation."""

from typing import Literal

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Number
from aos.plugins import effects
from aos.plugins.controls import guard

from .lifecycle import LOCK


class Request(Wire):
    repo: Name
    board: Number
    marker: Name
    fingerprint: Name


class Edit(Request):
    action: Literal["plan", "heartbeat", "close"]
    expected: Name | None
    before: Name
    after: Name
    opened: bool
    report: Name | None


class Report(Request):
    comment: Number


class Status(Wire):
    board: Number
    before: Name
    after: Name
    phase: Literal["report", "edit", "close", "confirmed"]
    comment: Number | None


def status(row):
    return {k: row[k] for k in Status.__struct_fields__}


def lookup(ctx, p):
    row = ctx.get("board-edit/" + p.marker)
    if row and row.get("absent"):
        raise Refused("board.intent_abandoned")
    if row and (row["sender"], row["board"], row["fingerprint"]) != (
        ctx.actor.seat,
        p.board,
        p.fingerprint,
    ):
        raise Refused("board.intent_reused")
    if row and row["phase"] != "confirmed" and ctx.get(LOCK) != {"edit": p.marker}:
        raise Refused("board.stale_transition")
    return row


def prepare(ctx, p, step):
    if step != "report":
        guard(ctx, issue=p.board, action="update")
    return effects.prepare(
        ctx,
        effects.Prepare(
            kind="post",
            target=f"board-{step}",
            revision=p.marker,
            fingerprint=p.fingerprint,
            issue=p.board,
        ),
    )


def start(ctx, p):
    row = lookup(ctx, p)
    if row:
        return status(row)
    if ctx.get(LOCK) or ctx.scan("board-pending/"):
        raise Refused("board.reconcile_first")
    active = ctx.get("board-state/current") or {}
    if (
        not p.opened
        or active.get("board") != p.board
        or active.get("version", p.before) != p.before
    ):
        raise Refused("board.stale_board")
    if (p.action != "heartbeat" or p.expected is not None) and p.expected != p.before:
        raise Refused("board.stale_version")
    step = "report" if p.action == "close" else "edit"
    row = {
        "sender": ctx.actor.seat,
        "repo": p.repo,
        "board": p.board,
        "before": p.before,
        "report": p.report,
        "after": p.after,
        "fingerprint": p.fingerprint,
        "phase": step,
        "comment": None,
        "effect": prepare(ctx, p, step),
    }
    ctx.put(LOCK, {"edit": p.marker})
    ctx.put("board-edit/" + p.marker, row)
    return status(row)


def resolve(ctx, row, proof):
    effect = row["effect"]
    effects.reconcile(
        ctx,
        effects.Resolve(
            key=effect["key"],
            attempt=effect["attempt"],
            outcome="done",
            evidence=digest(proof),
        ),
    )


def reported(ctx, p):
    row = lookup(ctx, p)
    if not row or row["phase"] == "edit" or row["comment"] not in (None, p.comment):
        raise Refused("board.invalid_report")
    if row["phase"] == "report":
        resolve(ctx, row, [p.board, p.marker, p.comment])
        row.update(phase="close", comment=p.comment, effect=prepare(ctx, p, "close"))
        ctx.put("board-edit/" + p.marker, row)
    elif row.pop("retry_close", False):
        row["effect"] = prepare(ctx, p, "close")
        ctx.put("board-edit/" + p.marker, row)
    return status(row)


def finish(ctx, p):
    row = lookup(ctx, p)
    if not row or row["phase"] == "report":
        raise Refused("board.out_of_order")
    if row["phase"] != "confirmed":
        resolve(ctx, row, [p.board, p.marker, row["after"], row["comment"]])
        # Keep a tombstone so a late publisher cannot fall back to discovery.
        active = (
            {"board": None}
            if row["phase"] == "close"
            else {"board": p.board, "version": row["after"]}
        )
        ctx.put("board-state/current", active)
        ctx.delete(LOCK)
        row.update(phase="confirmed")
        ctx.put("board-edit/" + p.marker, row)
    return status(row)


operations = tuple(
    Operation(
        "board." + name,
        params,
        fn,
        ("director",),
        "board.lifecycle." + name,
        Status,
        internal=True,
        replay="resource",
    )
    for name, params, fn in (
        ("edit", Edit, start),
        ("reported", Report, reported),
        ("finish", Request, finish),
    )
)

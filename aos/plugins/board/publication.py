"""Commit one publication attempt, then its verified destination and lane wake."""

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Number
from aos.plugins import effects
from aos.plugins.controls import guard

from . import orders


class Intent(Wire):
    board: Number
    lane: Name
    marker: Name
    fingerprint: Name
    repo: Name


class Confirmation(Intent):
    comment: Number


class Attempt(Wire):
    board: Number
    marker: Name
    phase: str
    comment: Number | None = None


def intent(ctx, p):
    path = "publication/" + p.marker
    prior = ctx.get(path)
    if prior:
        if prior["phase"] == "absent":
            raise Refused("board.intent_abandoned")
        if (prior["lane"], prior["fingerprint"], prior["repo"], prior["sender"]) != (
            p.lane,
            p.fingerprint,
            p.repo,
            ctx.actor.seat,
        ):
            raise Refused("board.intent_reused")
        return {k: prior[k] for k in ("board", "marker", "phase", "comment")}
    active = ctx.get("board-state/current")
    if ctx.get("board-state/transition") or (active and active["board"] != p.board):
        raise Refused("board.rotation_in_progress")
    sender = ctx.get("seat/" + ctx.actor.seat)
    lanes = []
    if p.lane == "all":
        if ctx.actor.role != "director":
            raise Refused("board.wrong_lane")
        for name, record in ctx.scan("lane/").items():
            child = ctx.get("seat/" + record["seat"])
            if child["active"] and child["parent"] == ctx.actor.seat:
                lane = name.split("/", 1)[1]
                guard(ctx, lane=lane, action="post")
                if ctx.get("freeze-lane/" + lane):
                    raise Refused("handoff.frozen_lane")
                lanes.append(lane)
        if not lanes:
            raise Refused("board.no_active_lanes")
    recipient = None
    if ctx.actor.role == "coordinator":
        recipient = sender["parent"]
        if (
            sender["lane"] != p.lane
            or not recipient
            or ctx.get("seat/" + recipient)["role"] != "director"
        ):
            raise Refused("board.wrong_lane")
    effect = effects.prepare(
        ctx,
        effects.Prepare(
            kind="post",
            target=p.repo,
            revision=p.marker,
            fingerprint=p.fingerprint,
            lane=p.lane,
        ),
    )
    result = {
        "board": p.board,
        "marker": p.marker,
        "phase": "attempting",
        "comment": None,
    }
    ctx.put(
        path,
        {
            **result,
            "effect": effect,
            "sender": ctx.actor.seat,
            "recipient": recipient,
            "lanes": lanes,
            "fingerprint": p.fingerprint,
            "lane": p.lane,
            "repo": p.repo,
        },
    )
    ctx.put(
        "board-pending/" + p.marker,
        {
            "board": p.board,
            "marker": p.marker,
            "repo": p.repo,
            "fingerprint": p.fingerprint,
            "lane": p.lane,
        },
    )
    return result


def confirm(ctx, p):
    path = "publication/" + p.marker
    row = ctx.get(path)
    if (
        not row
        or row["board"] != p.board
        or (row["sender"] != ctx.actor.seat and ctx.actor.role != "operator")
        or any(row[k] != getattr(p, k) for k in ("lane", "fingerprint", "repo"))
    ):
        raise Refused("board.wrong_intent")
    if row["phase"] == "absent":
        raise Refused("board.intent_abandoned")
    if row["comment"] and row["comment"] != p.comment:
        raise Refused("board.duplicate_destination")
    effect = row["effect"]
    effects.reconcile(
        ctx,
        effects.Resolve(
            key=effect["key"],
            attempt=effect["attempt"],
            outcome="done",
            evidence=digest([p.repo, p.board, p.comment]),
        ),
    )
    if not row["comment"]:
        ctx.delete("board-pending/" + p.marker)
        ctx.put(path, {**row, "phase": "confirmed", "comment": p.comment})
    if row.get("lanes"):
        if not row["comment"]:
            for lane in row["lanes"]:
                key = "board/" + digest([p.marker, lane])
                if ctx.get(key):
                    raise Refused("board.conflicting_target")
                ctx.put(
                    key,
                    {
                        "board": p.board,
                        "comment": p.comment,
                        "lane": lane,
                        "marker": p.marker,
                        "read": False,
                    },
                )
        return {"order": p.marker}
    result = orders.store_order(ctx, p)
    if row.get("recipient") and not row["comment"]:
        key = "board/" + p.marker
        ctx.put(key, {**ctx.get(key), "recipient": row["recipient"]})
    return result


operations = (
    Operation(
        "board.prepare",
        Intent,
        intent,
        ("director", "coordinator"),
        "board.publication.prepared",
        Attempt,
        internal=True,
        replay="resource",
    ),
    Operation(
        "board.confirm",
        Confirmation,
        confirm,
        ("director", "coordinator", "operator"),
        "board.directive.accepted",
        orders.Accepted,
        internal=True,
        replay="resource",
    ),
)

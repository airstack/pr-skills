"""Short-lived T3 settle clearance is scoped to the supervisor and merger executions."""

from typing import Literal, get_args

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.types import Number
from aos.plugins.seats import Role

from .readiness import Completion, Ready, ready


class Check(Wire):
    pr: Number
    root: Name
    merger: Name
    root_execution: Name
    merger_execution: Name
    basis: Literal["pinned", "disabled"]


class Checked(Wire):
    pr: Number
    expires_ms: Number


def parties(ctx, root, merger):
    supervisor = ctx.get("seat/" + root)
    child = ctx.get("seat/" + merger)
    if (
        not supervisor
        or not child
        or not supervisor["active"]
        or not child["active"]
        or child["role"] != "merger"
        or child["parent"] != root
    ):
        raise Refused("thread.invalid_assignment")
    return supervisor, child


def record(ctx, p):
    supervisor, child = parties(ctx, p.root, p.merger)
    if (
        ctx.actor.seat != p.root
        or supervisor["execution"] != p.root_execution
        or child["execution"] != p.merger_execution
    ):
        raise Refused("thread.receiver_changed")
    result = {"pr": p.pr, "expires_ms": ctx.now_ms + 60000}
    ctx.put(
        f"thread/clear/{p.pr}",
        {
            **result,
            "basis": p.basis,
            "root": p.root_execution,
            "merger": p.merger_execution,
        },
    )
    return result


def guard_merge(ctx, pr, root, merger):
    supervisor, child = parties(ctx, root, merger)
    row = ctx.get(f"thread/clear/{pr}") or {}
    if (
        row.get("root") != supervisor["execution"]
        or row.get("merger") != child["execution"]
        or not 0 < row["expires_ms"] - ctx.now_ms <= 60000
    ):
        raise Refused("thread.settle_clearance_required")
    ctx.valid_until_ms = min(ctx.valid_until_ms or row["expires_ms"], row["expires_ms"])


operations = (
    Operation(
        "thread.ready",
        Completion,
        ready,
        get_args(Role),
        "thread.completion.inspected",
        Ready,
        kind="read",
        internal=True,
    ),
    Operation(
        "thread.clearance",
        Check,
        record,
        ("director", "queue", "work-on-issue"),
        "thread.clearance.verified",
        Checked,
        internal=True,
        replay="resource",
    ),
)

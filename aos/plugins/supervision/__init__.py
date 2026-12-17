"""A bounded, read-only independent health check and a fenced worker tick."""

from aos.core.api import Name, Operation, Wire

from .defer import WAITS
from .defer import operations as waits
from .facts import project as project
from .progress import TIMERS, Progress, configure_op, forget, runtime
from .timers import CLOCK, clear, evaluate


class Empty(Wire):
    pass


class Overdue(Wire):
    scope: str
    reason: str
    age_s: int
    operator_due: bool


class Health(Progress):
    pending: int
    held: int
    overdue: int
    operator_due: int
    oldest: list[Overdue]
    paused: bool
    manual: bool
    generation: Name | None
    roots: int


def retire(ctx, op, params, result):
    """Withdraw alerts already sent to supervisors, in the retirement commit."""
    sid = params.seat
    scope = "seat/" + sid
    clock = ctx.get(CLOCK + scope)
    if clock:
        clear(ctx, scope, clock)
        ctx.delete(CLOCK + scope)
    forget(ctx, TIMERS + sid, "supervision/stall/" + sid)
    if ctx.get(WAITS + sid):
        ctx.delete(WAITS + sid)


def inspect(ctx, p):
    return evaluate(ctx, write=False) | runtime(ctx, False)


def tick(ctx, p):
    return evaluate(ctx, write=True) | runtime(ctx, True)


operations = (
    *waits,
    configure_op,
    Operation(
        "supervision.health",
        Empty,
        inspect,
        ("operator", "director", "queue"),
        "supervision.health.inspected",
        Health,
        kind="read",
    ),
    Operation(
        "supervision.tick",
        Empty,
        tick,
        ("operator",),
        "supervision.alert.updated",
        Health,
        internal=True,
        replay="resource",
    ),
)

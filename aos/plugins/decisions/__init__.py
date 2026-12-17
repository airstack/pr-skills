"""Advisory and binding questions share a lifecycle, without granting writes."""

from aos.core.api import Operation

from . import contracts as c
from . import rules
from .rules import pending

__all__ = ("operations", "pending")
requesters = ("owner", "coordinator", "director", "queue", "work-on-issue")
operations = (
    Operation(
        "decision.expire",
        c.Tick,
        rules.expire,
        ("operator",),
        "decision.deadline.reached",
        c.Expired,
        internal=True,
        replay="resource",
    ),
    Operation(
        "decision.ask",
        c.Ask,
        rules.ask,
        requesters,
        "decision.request.created",
        c.Decision,
        replay="resource",
    ),
    Operation(
        "decision.answer",
        c.Answer,
        rules.answer,
        ("ruler",),
        "decision.response.recorded",
        c.Decision,
        replay="resource",
    ),
    Operation(
        "decision.close",
        c.Resolve,
        rules.close,
        requesters,
        "decision.request.closed",
        c.Decision,
        replay="resource",
    ),
    Operation(
        "decision.escalate",
        c.Resolve,
        rules.escalate,
        requesters,
        "decision.request.escalated",
        c.Decision,
        replay="resource",
    ),
    Operation(
        "decision.status",
        c.Lookup,
        rules.status,
        (*requesters, "ruler"),
        "decision.request.inspected",
        c.Decision,
        kind="read",
    ),
)

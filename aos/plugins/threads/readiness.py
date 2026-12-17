"""A readiness result never authorizes settlement or retires the execution."""

from typing import Literal

from aos.core.api import Name, Refused, Wire
from aos.core.identity import check_frozen

Requirement = Literal["not_required", "verified"]


class Completion(Wire):
    execution: Name
    report: Requirement


class Ready(Completion):
    seat: Name
    ready: bool


def ready(ctx, p):
    seat = ctx.actor.seat
    if ctx.actor.execution != p.execution:
        raise Refused("stale_execution")
    check_frozen(ctx, seat)
    if ctx.get("children/" + seat):
        raise Refused("seat.active_children")
    if ctx.get("effects/seat/" + seat):
        raise Refused("seat.effects_open")
    if ctx.actor.role == "director":
        from ..board.lifecycle import check_completion

        check_completion(ctx)
    if ctx.get("decisions/open/" + seat):
        raise Refused("seat.decision_open")
    work = ctx.get("assignment/" + seat)
    if work and work["phase"] != "released":
        raise Refused("seat.assignment_open")
    lease = ctx.get("landing/lease") or {}
    if lease.get("phase") not in (None, "idle") and seat in (
        lease.get("root"),
        lease.get("merger"),
    ):
        raise Refused("thread.landing_active")
    return {
        "seat": seat,
        "execution": ctx.actor.execution,
        "report": p.report,
        "ready": True,
    }

"""Shared assignment and control checks, including unchanged request retries."""

from aos.core import identity
from aos.core.api import Refused
from aos.plugins import controls

from .evidence import fresh, observation, outstanding


def active(ctx, seat, *, allow_lost=False):
    identity.check_frozen(ctx, seat)
    row = ctx.get("seat/" + seat)
    if not row or (not row["active"] and not (allow_lost and row.get("lost"))):
        raise Refused("scheduler.inactive_seat")
    return row


def subjects(issues, prs):
    for issue in issues:
        yield "issue", issue
    for pr in prs:
        yield "pr", pr


def check_controls(ctx, issues, prs, lane=None, action="write", owner=None):
    if lane and ctx.get("freeze-lane/" + lane):
        raise Refused("handoff.frozen_lane")
    if owner and any(
        (ctx.get("control/seat/" + owner + suffix) or {}).get("active")
        for suffix in ("", "/" + action)
    ):
        raise Refused("seat_held")
    controls.guard(ctx, lane=lane, action=action)
    for kind, number in subjects(issues, prs):
        if ctx.get(f"freeze-{kind}/{number}"):
            raise Refused("handoff.frozen_subject")
        controls.guard(ctx, **{kind: number}, lane=lane, action=action)


def parents(ctx, owner, *, allow_lost=False):
    seat = active(ctx, owner, allow_lost=allow_lost)
    if seat["role"] != "owner":
        raise Refused("scheduler.owner_required")
    supervisor = seat["parent"]
    manager = active(ctx, supervisor)
    root = manager.get("parent") or supervisor
    if root not in (ctx.get("fleet/roots") or ()) or active(ctx, root)["role"] not in (
        "director",
        "queue",
        "work-on-issue",
    ):
        raise Refused("scheduler.root_required")
    if seat.get("lane") and manager.get("lane") and seat["lane"] != manager["lane"]:
        raise Refused("scheduler.wrong_lane")
    return supervisor, root, manager.get("lane") or seat.get("lane")


def guard(ctx, owner, *, pr=None, issue=None, write=True, land=False, action="write"):
    """Check one assignment. Only a standalone offline fixture can omit it."""
    work = ctx.get("assignment/" + owner)
    if not work and not ctx.production:
        return None
    if not work or work["phase"] != "dispatched":
        raise Refused("scheduler.not_dispatched")
    if parents(ctx, owner) != (work["supervisor"], work["root"], work["lane"]):
        raise Refused("scheduler.supervisor_changed")
    if (pr and pr not in work["prs"]) or (issue and issue not in work["issues"]):
        raise Refused("scheduler.outside_scope")
    if write and work["terminal"] == "review":
        raise Refused("scheduler.review_only")
    if land and work["terminal"] != "land":
        raise Refused("scheduler.landing_denied")
    for kind, number in subjects(work["issues"], work["prs"]):
        if ctx.get(f"reservation/{kind}/{number}") != {
            "owner": owner,
            "root": work["root"],
        }:
            raise Refused("scheduler.reservation_changed")
    fresh(ctx, issues=work["issues"], prs=work["prs"])
    for linked in work["issues"]:
        if set(ctx.get(f"scheduler/linked/{linked}") or ()) - set(work["prs"]):
            raise Refused("scheduler.rebind_required")
    if pr:
        row = observation(ctx, pr)
        if row["state"] != "open" or not set(row["issues"]).issubset(work["issues"]):
            raise Refused("scheduler.rebind_required")
    actions = (
        ("merge",)
        if land
        else (("update", "commit", "push") if action == "update" else (action,))
    )
    for control_action in actions:
        check_controls(
            ctx, work["issues"], work["prs"], work["lane"], control_action, owner
        )
    return work


def check_release(ctx, owner):
    work = ctx.get("assignment/" + owner)
    if not work or work["phase"] == "released":
        return
    if ctx.get("children/" + owner):
        raise Refused("scheduler.children_active")
    if ctx.get("decisions/open/" + owner):
        raise Refused("scheduler.decisions_open")
    if ctx.get("effects/seat/" + owner) or any(
        ctx.get(f"effects/{kind}/{number}")
        for kind, number in subjects(work["issues"], work["prs"])
    ):
        raise Refused("scheduler.effects_open")
    if any(outstanding(ctx, pr) for pr in work["prs"]):
        raise Refused("scheduler.landing_outstanding")

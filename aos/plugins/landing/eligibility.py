"""Common assignment, review and queue predicates for previews and real grants."""

from aos.core.api import Context, Refused
from aos.core.identity import check_frozen
from aos.plugins import controls
from aos.plugins.decisions import pending
from aos.plugins.rounds.rules import CLEAN, ROOTS, require_provider, verify_current
from aos.plugins.scheduler import guard

INCIDENT = "landing/incident"


def active_seat(ctx: Context, seat: str, *roles: str) -> dict:
    row = ctx.get(f"seat/{seat}")
    if not row or not row.get("active") or row.get("role") not in roles:
        raise Refused("landing.inactive_seat")
    check_frozen(ctx, seat)
    return row


def eligible(ctx: Context, request, owner: str, issue: int, *, preview=False) -> str:
    if not preview:
        require_provider(ctx)
        if ctx.production and (
            not request.evidence or not request.evidence.target_allowed
        ):
            raise Refused("landing.target_not_allowed")
    pr = request.pr
    for scope in ("fleet", f"pr/{pr}"):
        if (ctx.get(f"control/{scope}") or {}).get("active"):
            raise Refused("landing.held")
    assignment = guard(ctx, owner, pr=pr, issue=issue, land=True)
    owner_seat = active_seat(ctx, owner, "owner")
    controls.guard(ctx, pr=pr, issue=issue, lane=owner_seat.get("lane"), action="merge")
    review = ctx.get(f"review/{pr}") or {}
    if (
        review.get("status") not in CLEAN
        or review.get("head") != request.head
        or review.get("owner") != owner
        or request.plan != review.get("id")
        and (request.plan is not None or review.get("classification"))
    ):
        raise Refused("landing.review_required")
    if not preview and (ctx.production or review.get("id")):
        verify_current(ctx, pr, request.head, request.plan, request.evidence, owner)
    root = owner_seat["parent"]
    parent = active_seat(ctx, root, *ROOTS, "coordinator")
    if parent["role"] == "coordinator":
        root = parent["parent"]
        active_seat(ctx, root, *ROOTS)
    if assignment and assignment["root"] != root:
        raise Refused("landing.wrong_root")
    return root


def check_queue(ctx, pr, row):
    fix = (ctx.get(INCIDENT) or {}).get("issue")
    if fix and fix != row["issue"]:
        raise Refused("landing.main_red")
    for dep in row.get("after", ()):
        if (ctx.get(f"landing/pr/{dep}") or {}).get("phase") != "landed" and (
            ctx.get(f"scheduler/pr/{dep}") or {}
        ).get("state") != "merged":
            raise Refused("landing.dependency_pending")
    observed = ctx.get(f"scheduler/pr/{pr}") or {}
    if observed and (observed["state"] != "open" or observed["head"] != row["head"]):
        raise Refused("landing.stale_head")
    if fix and ctx.production and fix not in observed.get("issues", ()):
        raise Refused("landing.unlinked_repair")
    signals = observed.get("signals") or {}
    if signals.get("ci") in ("FAILURE", "ERROR"):
        raise Refused("landing.checks_failed")
    if (
        signals.get("ci") in ("PENDING", "EXPECTED")
        or signals.get("mergeable") == "CONFLICTING"
        or signals.get("decision") == "CHANGES_REQUESTED"
    ):
        raise Refused("landing.checks_pending")
    if pending(ctx, row["owner"], pr):
        raise Refused("landing.ruling_pending")
    if ctx.get(f"effects/pr/{pr}"):
        raise Refused("landing.unresolved_effect")
    if ctx.production:
        signed = ctx.get(f"signoff/{pr}") or {}
        if any(signed.get(k) != row[k] for k in ("head", "owner", "plan")):
            raise Refused("landing.signoff_required")
    for seat in (row["root"], row["owner"]):
        if any(
            (ctx.get("control/seat/" + seat + s) or {}).get("active")
            for s in ("", "/merge")
        ):
            raise Refused("seat_held")

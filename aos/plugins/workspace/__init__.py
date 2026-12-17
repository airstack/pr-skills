"""Authority checks for local artifacts. Paths stay on the owning machine."""

from typing import Literal

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.identity import ancestors, check_frozen
from aos.core.types import Number
from aos.plugins import controls, inbox, seats


class Access(Wire):
    action: Literal["scratch", "create", "inspect", "cleanup"]
    pr: Number | None = None
    issue: Number | None = None
    lane: Name | None = None
    fleet: bool = False


class Grant(Wire):
    seat: Name
    scope: str


def access(ctx, p):
    seat = ctx.actor.seat
    wanted = [
        f"{k}/{v}" for k in ("pr", "issue", "lane") if (v := getattr(p, k)) is not None
    ]
    if p.fleet:
        wanted.append("fleet")
    if len(wanted) > 1:
        raise Refused("workspace.ambiguous_scope")
    scope = wanted[0] if wanted else "seat/" + seat
    if p.action != "inspect":
        check_frozen(ctx, seat)
        controls.guard(ctx, pr=p.pr, issue=p.issue, lane=p.lane)
        if p.lane and ctx.get("freeze-lane/" + p.lane):
            raise Refused("handoff.frozen_lane")
        if (p.pr or p.issue) and ctx.get("freeze-" + scope):
            raise Refused("handoff.frozen_subject")
    if ctx.actor.role not in ("operator", "director"):
        allowed = inbox.selectors(ctx, seat)
        if ctx.actor.role not in ("queue", "coordinator"):
            allowed.discard("fleet")
        if p.pr or p.issue:
            owner = (ctx.get("reservation/" + scope) or {}).get("owner")
            if owner:
                check_frozen(ctx, owner)
                if any(r["seat"] == seat for r in ancestors(ctx, owner)):
                    allowed.add(scope)
        if scope not in allowed:
            raise Refused("workspace.outside_scope")
    return {"seat": seat, "scope": scope}


operations = (
    Operation(
        "workspace.access",
        Access,
        access,
        ("operator", *seats.Role.__args__),
        "workspace.access.checked",
        Grant,
        kind="read",
    ),
)

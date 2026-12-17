"""Logical seats survive execution changes. Receiver and lane ownership are exclusive."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.identity import ancestors, check_frozen
from aos.core.registry import digest
from aos.core.types import Number

from .. import inbox
from .inventory import Filter, Inventory, inventory

Role = Literal[
    "director",
    "coordinator",
    "owner",
    "reviewer",
    "merger",
    "implementer",
    "ruler",
    "queue",
    "work-on-issue",
    "designer",
]
Route = Annotated[
    str, msgspec.Meta(min_length=1, max_length=512, pattern=r"^[^\s]+(?![\s\S])")
]
roots = ("director", "queue", "work-on-issue")
managers = ("operator", *roots, "coordinator", "owner")
children = {
    "director": {"owner", "coordinator", "merger", "ruler", "designer"},
    "queue": {"owner", "merger", "ruler", "designer"},
    "work-on-issue": {
        "owner",
        "merger",
        "ruler",
        "designer",
        "implementer",
        "reviewer",
    },
    "owner": {"reviewer", "implementer", "ruler"},
    "coordinator": {"owner", "ruler", "designer"},
}


class Bind(Wire):
    seat: Name
    execution: Name
    role: Role
    identity: Name
    profile: Literal["security-reader"] | None = None
    parent: Name | None = None
    lane: Name | None = None
    pr: Number | None = None
    issue: Number | None = None
    route: Route | None = None
    routing_verified: bool = False
    model: Name | None = None
    effort: Name | None = None
    harness: Literal["claude", "codex"] | None = None
    native: Route | None = None


class Inspect(Wire):
    seat: Name


class Status(Wire):
    seat: Name
    execution: Name
    role: Role
    parent: Name | None
    lane: Name | None
    active: bool
    frozen: bool
    lost: bool
    children: list[Name]


def status(ctx, p):
    row = ctx.get("seat/" + p.seat)
    if not row or (
        ctx.actor.role != "operator"
        and not any(r["seat"] == ctx.actor.seat for r in ancestors(ctx, p.seat))
    ):
        raise Refused("seat.outside_scope")
    chain = list(ancestors(ctx, p.seat))
    return {
        **{k: row[k] for k in ("seat", "execution", "role", "parent", "lane")},
        "active": all(r["active"] for r in chain),
        "lost": row.get("lost", False),
        "frozen": any(ctx.get("freeze/" + r["seat"]) for r in chain),
        "children": ctx.get("children/" + p.seat) or [],
    }


class Retire(Wire):
    seat: Name
    execution: Name
    evidence: Name | None = None
    release_request: Name | None = None


class Continue(Wire):
    seat: Name
    previous: Name
    execution: Name
    route: Route
    routing_verified: bool = False


class Bound(Wire):
    seat: Name
    execution: Name


class Retired(Wire):
    seat: Name
    active: bool


def register(
    ctx, seat, execution, route, *, harness=None, native=None, model=None, effort=None
):
    """Claim a single concrete delivery address, rejecting every fenced route."""
    key = "execution/" + execution
    address = "route/" + digest(route)
    if ctx.get(key) or ctx.get(address):
        raise Refused("seat.receiver_in_use_or_fenced")
    protocol, _, address_id = route.partition(":")
    if protocol in ("claude", "codex") and address_id:
        if harness not in (None, protocol) or native not in (None, address_id):
            raise Refused("seat.native_mismatch")
        harness, native = protocol, address_id
    if native and not harness:
        raise Refused("seat.harness_required")
    claim = {"seat": seat, "execution": execution, "active": True}
    if native:
        alias = "route/" + digest(f"{harness}:{native}")
        if alias != address:
            if ctx.get(alias):
                raise Refused("seat.receiver_in_use_or_fenced")
            ctx.put(alias, claim)
    receiver = {"seat": seat, "active": True, "route": route}
    for field, value in (
        ("started_ms", ctx.now_ms),
        ("harness", harness),
        ("native", native),
        ("model", model),
        ("effort", effort),
    ):
        if value:
            receiver[field] = value
    ctx.put(key, receiver)
    ctx.put(address, claim)


def fence(ctx, row, evidence, *, terminal=False):
    sid, execution = row["seat"], row["execution"]
    stopped = {"seat": sid, "active": False, "evidence": digest(evidence)}
    current = ctx.get("execution/" + execution) or {}
    ctx.put(
        "execution/" + execution,
        {**current, **stopped, "route": row["route"], "ended_ms": ctx.now_ms},
    )
    routes = {row["route"]}
    if current.get("native") and current.get("harness"):
        routes.add(f"{current['harness']}:{current['native']}")
    for route in routes:
        ctx.put("route/" + digest(route), {**stopped, "execution": execution})
    if terminal:
        ctx.retire_scopes.add("seat/" + sid)
    else:
        ctx.rotate_scopes.add("seat/" + sid)
    if row["role"] == "coordinator" and row["lane"]:
        ctx.rotate_scopes.add("lane/" + row["lane"])


def membership(ctx, row, add):
    parent, sid = row["parent"], row["seat"]
    index = "children/" + parent if parent else "fleet/roots"
    members = set(ctx.get(index) or [])
    if add:
        members.add(sid)
    else:
        members.discard(sid)
    ctx.put(index, sorted(members))


def record_author(ctx, owner, pr, identity):
    """Keep implementer evidence until its review subject is retired."""
    index = f"authors/pr/{pr}" if pr else "authors/owner/" + owner
    values = ctx.get(index) or []
    if identity not in values:
        ctx.put(index, sorted([*values, identity]))


def bind(ctx, p):
    key = "seat/" + p.seat
    if p.seat == "operator":
        raise Refused("seat.reserved")
    if ctx.get("retired-id/" + p.seat):
        raise Refused("seat_or_execution_in_use")
    if ctx.production and (not p.route or not p.routing_verified):
        raise Refused("seat.route_required")
    row = {**msgspec.to_builtins(p), "active": True, "route": p.route or p.execution}
    # Session association belongs to this execution and must never carry to a successor.
    if p.profile and p.role != "reviewer":
        raise Refused("seat.profile_requires_reviewer")
    if not p.profile:
        row.pop("profile")
    row.pop("native")
    row.pop("harness")
    current = ctx.get(key)
    if p.role in roots:
        if p.parent or ctx.actor.role != "operator":
            raise Refused("seat.root_operator_required")
    else:
        parent = ctx.get("seat/" + p.parent) if p.parent else None
        if not parent or not parent["active"] or ctx.actor.seat != p.parent:
            raise Refused("parent_required")
        if p.role not in children.get(parent["role"], set()):
            raise Refused("invalid_child_role")
        if parent["lane"] and p.lane and p.lane != parent["lane"]:
            raise Refused("seat.lane_mismatch")
        row["lane"] = p.lane or parent["lane"]
        if (
            ctx.production
            and parent["role"] == "owner"
            and p.role in {"implementer", "reviewer"}
        ):
            from ..scheduler import guard

            guard(ctx, p.parent, pr=p.pr, issue=p.issue, write=p.role == "implementer")
    if current:
        check_frozen(ctx, p.seat)
        if current == row:
            run = ctx.get("execution/" + p.execution) or {}
            if (p.harness and run.get("harness") != p.harness) or (
                p.native and run.get("native") != p.native
            ):
                raise Refused("seat.native_mismatch")
            return {"seat": p.seat, "execution": p.execution}
        raise Refused("seat_or_execution_in_use")
    if p.role in ("director", "queue") and ctx.get("fleet/roots"):
        raise Refused("seat.root_exists")
    if p.role == "director":
        if ctx.get("fleet/director"):
            raise Refused("director_exists_or_denied")
        ctx.put("fleet/director", {"seat": p.seat})
    if p.role == "work-on-issue":
        from ..scheduler import check_root

        check_root(ctx, issue=p.issue, pr=p.pr)
    if p.role == "coordinator" and p.lane:
        if ctx.get("lane/" + p.lane):
            raise Refused("seat.lane_occupied")
        ctx.put("lane/" + p.lane, {"seat": p.seat})
    register(
        ctx,
        p.seat,
        p.execution,
        row["route"],
        harness=p.harness,
        native=p.native,
        model=p.model,
        effort=p.effort,
    )
    ctx.put(key, row)
    membership(ctx, row, True)
    if p.role == "implementer":
        record_author(ctx, p.parent, p.pr, p.identity)
    inbox.refresh(ctx, p.seat)
    return {"seat": p.seat, "execution": p.execution}


def retire(ctx, p):
    key = "seat/" + p.seat
    seat = ctx.get(key)
    if not seat or seat["execution"] != p.execution:
        raise Refused("stale_execution")
    if ctx.actor.role != "operator" and ctx.actor.seat != seat["parent"]:
        raise Refused("not_parent")
    check_frozen(ctx, p.seat)
    if not seat["active"] and not seat.get("lost"):
        raise Refused("seat_already_retired")
    if ctx.production and not p.evidence:
        raise Refused("seat.shutdown_required")
    if ctx.get("children/" + p.seat):
        raise Refused("seat.active_children")
    assignment = ctx.get("assignment/" + p.seat)
    if p.release_request is not None:
        from ..scheduler.assignments import release
        from ..scheduler.contracts import Intent

        assignment = release(ctx, Intent(p.seat, p.release_request))
    if assignment and assignment["phase"] != "released":
        raise Refused("seat.assignment_open")
    effects = ctx.get("effects/seat/" + p.seat)
    if effects:
        # Reconciliation verifies the destination after proving the merger stopped.
        lease = ctx.get("landing/lease") or {}
        if not (
            seat["role"] == "merger"
            and p.evidence
            and lease.get("phase") == "uncertain"
            and lease.get("merger") == p.seat
            and lease.get("execution") == p.execution
            and lease.get("effect")
            and effects == {lease["effect"]: "merge"}
        ):
            raise Refused("seat.effects_open")
    for decision in ctx.get("decisions/open/" + p.seat) or {}:
        item = ctx.get("decision/" + decision)
        if not item or p.seat in (item["owner"], item["requester"]):
            raise Refused("seat.decision_open")
    if seat["role"] == "director":
        from ..board.lifecycle import check_completion

        check_completion(ctx)
        # A transport ack does not consume a report or accept a referral.
        # Only this director can resolve those subjects. Handoff keeps its ID.
        if any(
            row.get("recipient") == p.seat and not row["read"]
            for row in ctx.scan("board/").values()
        ) or any(
            row["root"] == p.seat and not row["received"]
            for row in ctx.scan("referral/").values()
        ):
            raise Refused("seat.requests_open")
        ctx.delete("fleet/director")
    if seat["role"] == "coordinator" and seat["lane"]:
        ctx.delete("lane/" + seat["lane"])
    if seat.get("lost"):
        # Handoff already fenced the route and recorded when execution stopped.
        # Retiring its logical seat must not rewrite that evidence.
        prior = ctx.get("execution/" + p.execution) or {}
        if prior.get("active") is not False or prior.get("seat") != p.seat:
            raise Refused("seat.fence_required")
        ctx.retire_scopes.add("seat/" + p.seat)
    else:
        fence(ctx, seat, p.evidence, terminal=True)
    membership(ctx, seat, False)
    ctx.put(key, {**seat, "active": False, "lost": False})
    inbox.refresh(ctx, p.seat)
    return {"seat": p.seat, "active": False}


def resume(ctx, p):
    """A lost child keeps its assignment until its supervisor binds a new receiver."""
    key = "seat/" + p.seat
    row = ctx.get(key)
    if not row or not row.get("lost") or row["execution"] != p.previous:
        raise Refused("seat.not_lost")
    check_frozen(ctx, p.seat)
    if row["parent"] != ctx.actor.seat:
        raise Refused("not_parent")
    if ctx.production and not p.routing_verified:
        raise Refused("seat.route_required")
    register(ctx, p.seat, p.execution, p.route)
    ctx.put(
        key,
        {
            **row,
            "active": True,
            "lost": False,
            "execution": p.execution,
            "route": p.route,
        },
    )
    inbox.refresh(ctx, p.seat)
    return {"seat": p.seat, "execution": p.execution}


operations = (
    Operation(
        "seat.inventory",
        Filter,
        inventory,
        managers,
        "seat.inventory.inspected",
        Inventory,
        kind="read",
    ),
    Operation(
        "seat.status",
        Inspect,
        status,
        ("operator", *inbox.roles),
        "seat.execution.inspected",
        Status,
        kind="read",
    ),
    Operation("seat.bind", Bind, bind, managers, "seat.execution.bound", Bound),
    Operation(
        "seat.retire",
        Retire,
        retire,
        managers,
        "seat.execution.retired",
        Retired,
        repair=True,
    ),
    Operation(
        "seat.continue", Continue, resume, managers, "seat.execution.continued", Bound
    ),
)

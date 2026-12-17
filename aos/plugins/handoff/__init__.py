"""Freeze, fence, bind, inventory and release one logical seat."""

from hashlib import sha256
from hmac import compare_digest

from aos.core.api import Operation, Refused
from aos.core.identity import check_frozen
from aos.core.registry import digest

from .. import inbox, seats
from . import contracts as wire
from .inventory import lease_active, members, snapshot, subjects

readers = ("operator", *inbox.roles)
managers = seats.managers


def target(ctx, p, *, observe=False):
    row = ctx.get("seat/" + p.seat)
    if not row or not (
        ctx.actor.role == "operator"
        or ctx.actor.seat == row["parent"]
        or (observe and ctx.actor.seat == p.seat)
    ):
        raise Refused("handoff.supervisor_required")
    return row


def transfer(ctx, p, *phases):
    item = ctx.get("handoff/" + p.seat)
    if not item or item["transfer"] != p.transfer or item["phase"] not in phases:
        raise Refused("handoff.stale_step")
    return item


def phase(item):
    return {k: item[k] for k in ("transfer", "seat", "phase")}


def save(ctx, item, state, **updates):
    row = {**item, **updates, "phase": state}
    ctx.put("handoff/" + item["seat"], row)
    return phase(row)


def begin(ctx, p):
    seat = target(ctx, p)
    if not p.reason.strip() or not seat["active"] or seat["execution"] != p.execution:
        raise Refused("handoff.execution_or_reason")
    if ctx.get("transfer/" + p.transfer):
        raise Refused("handoff.transfer_used")
    check_frozen(ctx, p.seat)
    rows = members(ctx, p.seat)
    if any(ctx.get("freeze/" + s) for s in rows):
        raise Refused("handoff.overlap")
    scopes = subjects(ctx, rows)
    if lease_active(ctx, rows, scopes):
        raise Refused("handoff.stop_merger")
    locks = {"freeze/" + p.seat}
    locks.update(
        "freeze-" + scope for scope in scopes if scope.startswith(("pr/", "issue/"))
    )
    locks.update(
        "freeze-lane/" + r["lane"]
        for r in rows.values()
        if r["role"] == "coordinator" and r["lane"]
    )
    for path in locks:
        if ctx.get(path):
            raise Refused("handoff.overlap")
        ctx.put(path, {"seat": p.seat})
    ctx.put("transfer/" + p.transfer, {"seat": p.seat})
    return save(
        ctx,
        {
            "seat": p.seat,
            "transfer": p.transfer,
            "locks": sorted(locks),
            "reason": digest(p.reason),
        },
        "frozen",
    )


def disable(ctx, p):
    row = target(ctx, p)
    item = transfer(ctx, p, "frozen", "disabled", "bound", "attested")
    # A launch can fail before the claim is consumed. Fence this reservation
    # just like a bound execution after verifying that receiver is stopped.
    if item["phase"] == "disabled":
        row = {
            **row,
            "active": True,
            "execution": item["successor"],
            "route": item["route"],
            "model": item["model"],
            "effort": item["effort"],
        }
    if row["execution"] != p.execution or not row["active"]:
        raise Refused("handoff.wrong_execution")
    if not p.receiver_disabled or not p.evidence.strip() or not p.routing_verified:
        raise Refused("handoff.shutdown_or_routing_unverified")
    proof = "shutdown/" + digest([p.seat, p.evidence])
    if ctx.get(proof):
        raise Refused("handoff.reused_evidence")
    if ctx.get("execution/" + p.successor) or ctx.get("route/" + digest(p.route)):
        raise Refused("seat.receiver_in_use_or_fenced")
    rows = members(ctx, p.seat)
    if lease_active(ctx, rows, subjects(ctx, rows)):
        raise Refused("handoff.stop_merger")
    if item["phase"] == "frozen":
        children = {
            s: r["execution"] for s, r in rows.items() if s != p.seat and r["active"]
        }
        if p.survivors.keys() & p.lost.keys() or (p.survivors | p.lost) != children:
            raise Refused("handoff.child_proof_required")
        if any(rows[s]["parent"] in p.lost for s in p.survivors):
            raise Refused("handoff.lost_ancestor")
        for s in p.lost:
            seats.fence(ctx, rows[s], p.evidence)
            ctx.put("seat/" + s, {**rows[s], "active": False, "lost": True})
    elif p.survivors or p.lost or p.model or p.effort:
        raise Refused("handoff.recovery_scope")
    proofkey = "claim/" + p.claim_sha256
    if ctx.get(proofkey):
        raise Refused("handoff.reused_claim")
    ctx.put(proofkey, {"transfer": p.transfer})
    ctx.put(proof, {"execution": p.execution})
    reservation = {
        "seat": p.seat,
        "execution": p.successor,
        "transfer": p.transfer,
        "active": False,
    }
    ctx.put("route/" + digest(p.route), reservation)
    ctx.put("execution/" + p.successor, reservation)
    seats.fence(ctx, row, p.evidence)
    ctx.put("seat/" + p.seat, {**row, "active": False})
    return save(
        ctx,
        item,
        "disabled",
        successor=p.successor,
        route=p.route,
        claim=p.claim_sha256,
        model=p.model or row.get("model"),
        effort=p.effort or row.get("effort"),
        snapshot=None,
    )


def bind(ctx, p):
    item = transfer(ctx, p, "disabled")
    if (
        ctx.actor.seat != p.seat
        or ctx.actor.execution != item["successor"]
        or not compare_digest(sha256(p.claim.encode()).hexdigest(), item["claim"])
    ):
        raise Refused("handoff.wrong_claim")
    row = ctx.get("seat/" + p.seat)
    if row["parent"] and not ctx.get("seat/" + row["parent"])["active"]:
        raise Refused("handoff.parent_inactive")
    reservation = {
        "seat": p.seat,
        "execution": item["successor"],
        "transfer": p.transfer,
        "active": False,
    }
    for key in ("route/" + digest(item["route"]), "execution/" + item["successor"]):
        if ctx.get(key) != reservation:
            raise Refused("handoff.reservation_lost")
        ctx.delete(key)
    seats.register(ctx, p.seat, item["successor"], item["route"])
    ctx.put(
        "seat/" + p.seat,
        {
            **row,
            "execution": item["successor"],
            "route": item["route"],
            "active": True,
            "routing_verified": True,
            "model": item["model"],
            "effort": item["effort"],
        },
    )
    inbox.refresh(ctx, p.seat)
    return save(ctx, item, "bound", claim=None)


def inspect(ctx, p):
    target(ctx, p, observe=True)
    item = ctx.get("handoff/" + p.seat)
    if not item:
        return {}
    rows = members(ctx, p.seat)
    signature, keys, blocked = snapshot(ctx, rows)
    remaining = [k for k in keys if k > p.after]
    return {
        **phase(item),
        "members": len(rows),
        "snapshot": signature,
        "obligations": remaining[:32],
        "after": remaining[31] if len(remaining) > 32 else None,
        "blocked": blocked,
    }


def attest(ctx, p):
    item = transfer(ctx, p, "bound", "attested")
    if (ctx.actor.seat, ctx.actor.execution) != (p.seat, item["successor"]):
        raise Refused("handoff.successor_required")
    signature, _, blocked = snapshot(ctx, members(ctx, p.seat))
    if blocked or signature != p.snapshot:
        raise Refused("handoff.reconcile_required")
    if item.get("snapshot") == signature:
        return phase(item)
    return save(ctx, item, "attested", snapshot=signature)


def finish(ctx, p, item, state):
    for key in item["locks"]:
        ctx.delete(key)
    summary = phase(item)
    return save(ctx, summary, state)


def complete(ctx, p):
    row = target(ctx, p)
    item = transfer(ctx, p, "attested")
    if (
        not row["active"]
        or row["execution"] != p.successor
        or p.successor != item["successor"]
    ):
        raise Refused("handoff.wrong_execution")
    signature, _, blocked = snapshot(ctx, members(ctx, p.seat))
    if blocked or signature != item["snapshot"]:
        raise Refused("handoff.reconcile_required")
    return finish(ctx, p, item, "complete")


def abort(ctx, p):
    target(ctx, p)
    return finish(ctx, p, transfer(ctx, p, "frozen"), "aborted")


operations = (
    Operation(
        "handoff.begin", wire.Begin, begin, managers, "handoff.started", wire.Phase
    ),
    Operation(
        "handoff.inventory",
        wire.Inspect,
        inspect,
        readers,
        "handoff.inspected",
        wire.Inventory,
        kind="read",
    ),
    Operation(
        "handoff.disable",
        wire.Disable,
        disable,
        managers,
        "handoff.disabled",
        wire.Phase,
    ),
    Operation(
        "handoff.bind",
        wire.Bind,
        bind,
        ("successor", *inbox.roles),
        "handoff.bound",
        wire.Phase,
    ),
    Operation(
        "handoff.attest",
        wire.Attest,
        attest,
        inbox.roles,
        "handoff.attested",
        wire.Phase,
        replay="resource",
    ),
    Operation(
        "handoff.complete",
        wire.Complete,
        complete,
        managers,
        "handoff.completed",
        wire.Phase,
    ),
    Operation(
        "handoff.abort", wire.Step, abort, managers, "handoff.aborted", wire.Phase
    ),
)

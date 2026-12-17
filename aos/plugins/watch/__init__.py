"""Fence observations by collector generation while the service owns its OS lock."""

from typing import Annotated
from uuid import UUID

import msgspec

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.identity import OPERATOR
from aos.core.watcher import client
from aos.core.watcher.arming import arm


class Generation(Wire):
    generation: Name


def start(ctx, p):
    ctx.put("service/watcher", {"generation": p.generation})
    return {"generation": p.generation}


def stop(ctx, p):
    if (ctx.get("service/watcher") or {}).get("generation") != p.generation:
        raise Refused("stale_watcher")
    ctx.delete("service/watcher")
    return {"generation": p.generation}


operations = tuple(
    Operation(
        "watch." + name,
        Generation,
        fn,
        ("operator",),
        "watch.service." + name,
        Generation,
        internal=True,
        replay="resource",
    )
    for name, fn in (("start", start), ("stop", stop))
)


class Wait(Wire):
    scope: Annotated[str, msgspec.Meta(max_length=128)] | None = None
    timeout_ms: Annotated[
        int,
        msgspec.Meta(
            ge=0,
            le=86400000,
            description="Blocking time after authorization, independent of the request planning budget.",
        ),
    ] = 0


class Ack(Wire):
    delivery: UUID
    scope: Annotated[str, msgspec.Meta(max_length=128)] | None = None


class Waiting(Wire):
    delivery: dict | None
    mode: str
    next: str | None = None


class Acked(Wire):
    result: str


def wait(authority, request):
    store = authority.store
    receiver = None if authority.caller == OPERATOR else authority.caller
    plan = arm(store, receiver, request.scope, request.timeout_ms / 1000)
    if plan.immediate is not None:
        return plan.immediate
    reply = client.wait(store.directory, plan.scope, plan.timeout, plan.caller)
    return {
        "delivery": reply["delivery"],
        "mode": reply.get("mode", "watch"),
        "next": reply.get("next"),
    }


def ack(authority, request):
    receiver = None if authority.caller == OPERATOR else authority.caller
    return {"result": authority.store.ack(request.scope, request.delivery, receiver)}


roles = (
    "director",
    "coordinator",
    "owner",
    "implementer",
    "reviewer",
    "merger",
    "ruler",
    "queue",
    "work-on-issue",
    "designer",
    "operator",
)
operations += (
    Operation(
        "watch.wait",
        Wait,
        wait,
        roles,
        "watch.delivery.inspected",
        Waiting,
        kind="transport",
        replay="resource",
    ),
    Operation(
        "watch.ack",
        Ack,
        ack,
        roles,
        "watch.delivery.acknowledged",
        Acked,
        kind="transport",
        replay="resource",
    ),
)


class Mode(Wire):
    enabled: bool
    fleet: bool = False


def mode(ctx, p):
    if p.fleet and ctx.actor.role not in ("operator", "director", "queue"):
        raise Refused("watch.supervisor_required")
    if not p.fleet and ctx.actor.role == "operator":
        raise Refused("watch.seat_required")
    key = (
        "watch-mode/fleet" if p.fleet else "watch-mode/execution/" + ctx.actor.execution
    )
    if p.enabled:
        if ctx.get(key):
            ctx.delete(key)
    elif not ctx.get(key):
        ctx.put(key, {"manual": True})
    return {"enabled": p.enabled, "fleet": p.fleet}


operations += (
    Operation(
        "watch.mode", Mode, mode, roles, "watch.mode.changed", Mode, replay="resource"
    ),
)

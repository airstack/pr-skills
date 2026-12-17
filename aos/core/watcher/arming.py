"""Apply the same opt-in, scope and timeout policy to CLI and SDK waits."""

from dataclasses import dataclass
from math import isfinite

import msgspec

from ..api import Refused
from .config import settings


@dataclass(frozen=True)
class Arm:
    scope: str
    timeout: float
    caller: dict | None
    immediate: dict | None = None


def arm(store, receiver, scope, timeout, *, unified=None, explicit=False):
    if not scope and not receiver:
        raise Refused("bound_seat_required")
    if not isfinite(timeout) or not 0 <= timeout <= 86400:
        raise Refused("invalid_timeout")
    scope = scope or "@self"
    caller = msgspec.to_builtins(receiver)
    if store.production:
        cfg = settings(store.directory)
        if (
            unified is False
            or (unified is None and (not cfg.enabled or store.manual(receiver)))
            or store.manual()
        ):
            return Arm(
                scope,
                0,
                caller,
                {
                    "delivery": msgspec.to_builtins(store.wait(scope, receiver)),
                    "mode": "manual",
                    "next": "Check the board, inbox and PRs directly. Unified watch is disabled.",
                },
            )
        if not explicit:
            timeout = min(timeout, cfg.timeout)
    if receiver:
        store._check(receiver, "seat/" + receiver.seat if scope == "@self" else scope)
    return Arm(scope, timeout, caller)

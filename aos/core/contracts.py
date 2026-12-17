"""Discoverable contracts for exported events, previews and notification envelopes."""

from typing import Annotated, Literal
from uuid import UUID

import msgspec

from .api import Caller, Request, Resource, Result, Rev, Wire
from .registry import Config
from .types import Delivery, Notification


class Diagnostic(Wire):
    aos: Literal[1]
    v: Literal[1]
    id: UUID
    root: UUID
    parent: UUID | None
    depth: Annotated[int, msgspec.Meta(ge=0, le=32)]
    type: str
    at_ms: int
    fleet: UUID
    epoch: Rev
    producer: UUID
    actor: dict[str, str]
    scope: str
    data: dict[
        Literal["op", "code", "rev", "elapsed_us", "writes", "wakes", "outcome", "key"],
        str | int,
    ]
    seq: Rev | None = None


class Repair(Wire):
    request: Request
    pin: str
    resources: list[Resource]
    ranges: dict[str, Rev]
    snapshot: str
    notifications: list[tuple[str, str, str]]
    result: dict
    digest: str


class WatchRequest(Wire):
    version: int
    op: Literal["wait", "status", "stop"]
    scope: str = ""
    timeout: Annotated[float, msgspec.Meta(ge=0, le=86400)] = 0
    caller: Caller | None = None
    normal: Annotated[int, msgspec.Meta(ge=0, le=86400)] = 0
    low: Annotated[int, msgspec.Meta(ge=0, le=86400)] = 0
    fallback_after: Annotated[int, msgspec.Meta(ge=0, le=86400)] = 0
    unified: bool = False


def schemas():
    return {
        cls.__name__: msgspec.json.schema(cls)
        for cls in (
            Config,
            Request,
            Result,
            Diagnostic,
            Repair,
            WatchRequest,
            Notification,
            Delivery[Notification],
        )
    }

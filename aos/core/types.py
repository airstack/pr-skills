"""Shared wire constraints and the interface required by the state store."""

from typing import Annotated, Generic, Literal, Protocol, TypeVar
from uuid import UUID

import msgspec

Digest = Annotated[
    str, msgspec.Meta(min_length=16, max_length=16, pattern="^[0-9a-f]{16}$")
]
Head = Annotated[
    str, msgspec.Meta(min_length=40, max_length=40, pattern="^[0-9a-f]{40}$")
]
Number = Annotated[int, msgspec.Meta(gt=0, le=2**63 - 1)]
# Role names shared by role pages and managed seats.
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


class Signal(Protocol):
    def key(self) -> str: ...
    def scope(self) -> str: ...


T = TypeVar("T")


class Delivery(msgspec.Struct, Generic[T], frozen=True):
    id: UUID
    signal: T
    scope: str = ""
    epoch: int | None = None
    subject_rev: int | None = None


class Notification(
    msgspec.Struct, tag="work.pending", frozen=True, forbid_unknown_fields=True
):
    reason: str
    subject: str
    root: UUID
    key: str
    at_ms: int = 0

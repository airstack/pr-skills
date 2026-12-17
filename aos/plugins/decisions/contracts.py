"""Only short evidence references cross a decision boundary."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Wire
from aos.core.types import Head, Number

Reference = Annotated[
    str,
    msgspec.Meta(
        min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.:#/-]+(?![\s\S])"
    ),
]
Kind = Literal["advice", "ruling"]
Status = Literal[
    "pending", "answered", "abstained", "escalated", "closed", "superseded"
]


class Ask(Wire):
    owner: Name
    ruler: Name
    kind: Kind
    question: Reference
    revision: Number
    ref: Reference
    pr: Number | None = None
    issue: Number | None = None
    head: Head | None = None
    seconds: Annotated[int, msgspec.Meta(ge=1, le=86400)] = 600


class Lookup(Wire):
    id: Name


class Resolve(Lookup):
    ref: Reference


class Answer(Resolve):
    kind: Kind
    revision: Number
    abstain: bool = False


class Decision(Ask, kw_only=True):
    id: Name
    requester: Name
    execution: Name
    deadline_ms: Number
    status: Status
    response: Reference | None
    resolution: Reference | None
    expired: bool


class Tick(Wire):
    pass


class Expired(Wire):
    expired: int

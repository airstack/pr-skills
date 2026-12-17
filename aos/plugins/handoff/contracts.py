"""Request and response types for a supervised replacement."""

from typing import Annotated

import msgspec

from aos.core.api import Name, Wire

from ..seats import Route

Proof = Annotated[
    str, msgspec.Meta(min_length=1, max_length=500, pattern=r"^[^\r\n]+(?![\s\S])")
]
SHA256 = Annotated[
    str, msgspec.Meta(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
]


class Target(Wire):
    seat: Name


class Step(Target):
    transfer: Name


class Begin(Step):
    execution: Name
    reason: Proof


class Disable(Step):
    execution: Name
    evidence: Proof
    receiver_disabled: bool
    successor: Name
    route: Route
    routing_verified: bool
    claim_sha256: SHA256
    survivors: dict[Name, Name] = msgspec.field(default_factory=dict)
    lost: dict[Name, Name] = msgspec.field(default_factory=dict)
    model: Name | None = None
    effort: Name | None = None


class Bind(Step):
    claim: SHA256


class Attest(Step):
    snapshot: Name


class Complete(Step):
    successor: Name


class Phase(Wire):
    transfer: Name
    seat: Name
    phase: Name


class Inspect(Target):
    after: str = ""


class Inventory(Phase):
    members: int
    snapshot: Name
    obligations: list[str]
    after: str | None
    blocked: bool

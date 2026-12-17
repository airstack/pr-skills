"""The trusted adapter narrows machine inventory to portable model choices."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Wire
from aos.core.types import Number

Role = Literal[
    "director",
    "coordinator",
    "designer",
    "review-owner",
    "review-reader",
    "security-reader",
    "security-lead",
    "security-slice",
    "reader",
    "council",
    "merger",
    "implementer",
    "ruler",
    "work-on-issue",
    "queue",
]
Effort = Literal["minimal", "low", "medium", "high", "xhigh", "max"]
Minutes = Annotated[int, msgspec.Meta(ge=1, le=1440)]
Options = dict[Name, str | bool | int]


class Limits(Wire):
    compact_at: Number
    compact_max: Number
    auto: bool


class Route(Wire):
    model: Name
    vendor: Name | None
    instance: Name
    driver: Name
    via: Literal["t3", "harness"]
    options: Options
    efforts: tuple[Effort, ...] = ()


class Policy(Wire):
    role: Role
    revision: Name
    kind: Literal["seat", "read"]
    need: Literal["first", "all"]
    models: tuple[Name, ...]
    effort: Effort
    differ: Role | None
    routes: tuple[Route, ...]
    limits: Limits
    substitutes: dict[Name, Name]
    notes: tuple[Name, ...] = ()


class Select(Wire):
    policy: Policy
    pr: Number | None = None
    effort: Effort | None = None
    reason: Name | None = None


class Choice(Wire):
    model: Name
    instance: Name
    via: Literal["t3", "harness"]
    effort: Effort
    options: Options


class Selection(Wire):
    role: Role
    kind: Literal["seat", "read"]
    revision: Name
    limits: Limits
    choices: list[Choice]
    gaps: list[Name]
    notes: list[Name]


class Approve(Wire):
    policy: Policy
    reason: Name
    minutes: Minutes
    model: Name | None = None
    effort: Effort | None = None
    replace: Name | None = None
    lane: Name | None = None


class Avoid(Wire):
    instance: Name
    minutes: Minutes
    reason: Name
    model: Name | None = None


class Changed(Wire):
    expires_ms: Number


class Observation(Wire):
    session: Name
    harness: Literal["claude", "codex"]
    event: Literal["SessionStart", "PreCompact", "PostCompact", "Stop"]
    limits: Limits
    tokens: Number | None = None


class Observed(Wire):
    notice: Literal["none", "recover", "compact", "maximum"]

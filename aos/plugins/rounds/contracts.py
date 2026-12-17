"""Version-one review payloads. Raw file evidence is transient."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Rev, Wire
from aos.core.types import Head, Number

Level = Literal["reports", "docs", "standard", "performance", "security"]
Count = Annotated[int, msgspec.Meta(ge=0, le=64)]
Hash = Annotated[
    str, msgspec.Meta(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")
]
Path = Annotated[str, msgspec.Meta(min_length=1, max_length=4096)]
Branch = Annotated[str, msgspec.Meta(min_length=1, max_length=1024)]
RepositoryID = Annotated[str, msgspec.Meta(min_length=1, max_length=256)]
Roster = Annotated[tuple[Name, ...], msgspec.Meta(max_length=64)]
Disposition = Literal["approved", "nonblocking", "blocked"]
Status = Literal["pending", "approved", "nonblocking", "blocked", "stale"]


class File(Wire):
    path: Path
    changes: Rev
    previous: Path | None = None


class FileSummary(Wire):
    fingerprint: Hash
    docs: bool
    security: bool
    size: Rev


class Evidence(Wire):
    head: Head
    base: Head
    policy: Hash
    changed: Number
    issues: tuple[Number, ...]
    files: tuple[File, ...] = ()
    summary: FileSummary | None = None
    priority: Name | None = None
    urgent: bool = False
    depth: tuple[str, ...] = ()
    findings_only: tuple[Level, ...] = ()
    reports_exempt: bool = False
    target: Branch | None = None
    repository_id: RepositoryID | None = None
    target_allowed: bool = False
    policy_rules: Hash | None = None


class Classify(Wire):
    pr: Number
    owner: Name
    evidence: Evidence
    level: Level | None = None
    reads: Count | None = None
    cold: Count | None = None
    previous: Name | None = None
    carry_plan: Name | None = None
    reviewed_policy: Hash | None = None


class Classified(Wire):
    pr: Number
    classification: Name
    revision: Name
    level: Level
    reads: Count
    cold: Count
    restricted: bool


class Lookup(Wire):
    pr: Number
    evidence: Evidence | None = None


class Inspection(Classified):
    policy: Hash | None
    observed_policy: Hash | None
    status: Literal["recorded", "current", "stale"]
    reason: str | None = None


class Plan(Wire):
    pr: Number
    head: Head
    implementer: Name | None = None
    reviewer: Name | None = None
    readers: Roster = ()
    cold: Roster = ()
    classification: Name | None = None
    package: Hash | None = None
    cold_package: Hash | None = None
    package_base: Head | None = None
    verified_base: Head | None = None
    cold_base: Head | None = None
    previous: Name | None = None


class Verdict(Wire):
    pr: Number
    head: Head
    verdict: Disposition
    plan: Name | None = None
    package: Hash | None = None
    findings: Annotated[tuple[Name, ...], msgspec.Meta(max_length=16)] = ()
    edited: bool = False
    resolved: Annotated[tuple[Name, ...], msgspec.Meta(max_length=16)] = ()


class Check(Wire):
    pr: Number
    head: Head
    plan: Name | None = None
    evidence: Evidence | None = None


class Planned(Wire):
    pr: Number
    status: Status
    plan: Name


class Attested(Wire):
    pr: Number
    status: Status


class Summary(Planned):
    classification: Name | None
    received: Count
    cold_received: Count
    reads: Count
    cold: Count
    restricted: bool
    reason: str | None = None

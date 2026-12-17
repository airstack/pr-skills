"""Public planner surface. No SQL, environment or CLI dependencies."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

import msgspec

Name = Annotated[
    str,
    msgspec.Meta(
        min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*(?![\s\S])"
    ),
]
Resource = Annotated[
    str,
    msgspec.Meta(
        max_length=180, pattern=r"^[a-z][a-z0-9_.-]*(/[a-zA-Z0-9_.-]+)+(?![\s\S])"
    ),
]
Rev = Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)]
encode = msgspec.json.Encoder(order="sorted").encode


class Wire(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    pass


class Caller(Wire):
    seat: Name
    execution: Name


class Actor(Caller):
    role: Name


class Cause(Wire):
    root: UUID
    parent: UUID
    depth: Annotated[int, msgspec.Meta(ge=1, le=8)]


class Request(Wire):
    aos: int
    op: Name
    v: int
    fleet: UUID
    epoch: int
    caller: Caller
    payload: msgspec.Raw
    expect: Annotated[dict[Resource, Rev], msgspec.Meta(max_length=32)] = {}
    budget_ms: Annotated[int, msgspec.Meta(gt=0, le=30000)] = 2000
    round: Name | None = None
    cause: Cause | None = None


class Result(Wire):
    outcome: Literal[
        "ok",
        "pending",
        "refused",
        "error",
        "conflict",
        "unknown",
        "empty",
        "unavailable",
    ]
    code: str
    trace: UUID
    data: dict
    rev: int | None = None
    key: str | None = None
    aos: int = 1

    @property
    def exit_code(self):
        if self.outcome in ("ok", "pending", "empty"):
            return 0
        return 1 if self.outcome == "refused" else 2


class Refused(Exception):
    """Stable public code only. Never include arguments or private data."""

    next_command: str | None = None


@dataclass(frozen=True)
class Operation:
    name: str
    params: type
    plan: Callable
    roles: tuple[str, ...]
    event: str
    result: type
    kind: str = "mutate"
    v: int = 1
    repair: bool = False
    internal: bool = False
    replay: Literal["receipt", "resource", "verify"] = "receipt"
    prepare: Callable | None = None


@dataclass(frozen=True)
class Hook:
    name: str
    match: str
    mode: Literal["check", "required", "project"]
    run: Callable
    prefix: str = ""

    def matches(self, name):
        if self.match == "*":
            return True
        if self.match.endswith(".*"):
            return name.startswith(self.match[:-1])
        return self.match == name


@dataclass(frozen=True)
class Plugin:
    id: str
    slot: str
    operations: tuple[Operation, ...]
    api: int = 1
    hooks: tuple[Hook, ...] = ()
    requires: tuple[str, ...] = ()
    services: tuple[str, ...] = ()


class Context:
    """An optimistic read set and staged mutations for one logical operation."""

    def __init__(
        self,
        actor: Actor,
        now_ms: int,
        read: Callable,
        scan=None,
        *,
        production=False,
        repository_id=None,
    ):
        self.prepared = None
        self.actor = actor
        self.now_ms = now_ms
        self._read = read
        self._scan = scan
        self.production = production
        self.repository_id = repository_id
        self.provider = False
        self.valid_until_ms = None
        self.ranges = {}
        self.pending_checks = {}
        self.read_pending = None
        self.read_keys = None
        self.read_deliveries = None
        self.delivery_version = None
        self.rotate_scopes = set()
        self.retire_scopes = set()
        self.seen = {}
        self._original = {}
        self.changes = {}
        self.derived = set()
        self.wakes = set()

    def deliveries(self):
        """Inspect unconsumed domain hints, checking their generation at commit."""
        if self.read_deliveries is None:
            raise Refused("delivery_reader_required")
        self.delivery_version, rows = self.read_deliveries()
        return rows

    def pending(self, subject):
        """Verify absence again at commit before retiring an obligation."""
        if not self.read_pending:
            raise Refused("pending_reader_required")
        if subject not in self.pending_checks:
            self.pending_checks[subject] = self.read_pending(subject)
        return self.pending_checks[subject]

    def scan(self, prefix):
        """Read a namespace and track new/deleted rows for the final writer check."""
        if not prefix or not prefix.endswith("/") or self._scan is None:
            raise Refused("invalid_scan")
        rows = self._scan(prefix)
        self.ranges[prefix] = max((rev for _, rev, _ in rows), default=0)
        keys = {key for key in self.changes if key.startswith(prefix)}
        for key, rev, raw in rows:
            self.seen.setdefault(key, rev)
            self._original.setdefault(key, raw)
            keys.add(key)
        return {
            key: item for key in sorted(keys) if (item := self.get(key)) is not None
        }

    def revision(self, key):
        if key not in self.seen:
            rev, raw = self._read(key)
            self.seen[key] = rev
            self._original[key] = raw
        return self.seen[key]

    def before(self, key):
        """Return the value before any staged writes, retaining its precondition."""
        self.revision(key)
        raw = self._original[key]
        return msgspec.json.decode(raw) if raw is not None else None

    def candidates(self, prefix, after="", limit=32):
        """Page advisory candidates. Always read actual targets with get before acting."""
        if not prefix.endswith("/") or not 1 <= limit <= 128 or not self.read_keys:
            raise Refused("invalid_page")
        if after and not after.startswith(prefix):
            raise Refused("invalid_cursor")
        return self.read_keys(prefix, after, limit)

    def get(self, key):
        self.revision(key)
        raw = self.changes.get(key, self._original[key])
        return msgspec.json.decode(raw) if raw is not None else None

    def put(self, key, value):
        self.revision(key)
        raw = encode(value)
        if len(raw) > 65536:
            raise Refused("resource_too_large")
        self.changes[key] = raw

    def delete(self, key):
        self.revision(key)
        self.changes[key] = None

    def notify(self, scope, reason, subject):
        self.wakes.add((scope, reason, subject))

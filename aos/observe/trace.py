"""One invocation owns the writer. Child contexts contain only immutable IDs."""

import os
import time

# The native launcher path imports this module on every call. Take the lock
# from its C module and keep optional dependencies out of the import graph.
from _thread import RLock
from binascii import b2a_base64
from contextlib import contextmanager, suppress
from contextvars import ContextVar, copy_context

_current = ContextVar("aos_trace", default=None)
_LEVELS = ("off", "error", "warn", "info", "debug", "trace")
_KINDS = ("internal", "client", "plugin", "native", "state", "watch")
_OUTCOMES = (
    "unknown",
    "success",
    "failed",
    "deferred",
    "refused",
    "uncertain",
    "skipped",
    "committed",
    "rolled_back",
)
_FIELDS = frozenset(
    [
        "linked_trace",
        "pr",
        "issue",
        "head",
        "base",
        "revision",
        "round",
        "phase",
        "scope",
        "review_kind",
        "github_login",
        "verdict",
        "count",
        "attempt",
        "page",
        "route",
        "purpose",
        "method",
        "http_status",
        "input_bytes",
        "output_bytes",
        "complete",
        "cached",
        "reason",
        "code",
        "outcome",
        "status",
        "mode",
        "output_mode",
        "retry",
        "retryable",
        "result",
        "action",
        "source",
        "provider",
        "kind",
        "decision",
        "duration_us",
        "exit_code",
        "signal",
        "operation",
        "plugin",
        "hook",
        "previous_revision",
        "new_revision",
        "version",
        "changed",
        "suppressed",
        "fresh",
        "pending",
        "failed",
        "approved",
        "missing",
        "required",
        "errors",
        "warnings",
        "retries",
        "pages",
        "number",
        "size",
        "bytes",
        "delay_ms",
        "elapsed_ms",
        "available",
        "timeout_ms",
        "queue_position",
        "priority",
        "enabled",
        "dry_run",
        "ranges_more",
        "selection",
        "file",
        "revision",
        "lines",
        "emitted",
        "emitted_bytes",
        "omitted",
        "ranges",
        "truncated",
    ]
)
_PAIRS = 32


def _pairs(value):
    """Bounded line ranges. Longer lists keep the first pairs and a count."""
    if not isinstance(value, list):
        return None
    pairs = [
        [a, b]
        for a, b in (p for p in value if isinstance(p, (list, tuple)) and len(p) == 2)
        if type(a) is int and type(b) is int and 0 <= a <= b < (1 << 40)
    ]
    return pairs[:_PAIRS] if pairs or not value else None


def _attributes(fields):
    kept = {}
    if "ranges" in fields:
        pairs = _pairs(fields["ranges"])
        if pairs is not None:
            kept["ranges"] = pairs
            if len(fields["ranges"]) > len(pairs):
                kept["ranges_more"] = len(fields["ranges"]) - len(pairs)
    kept.update(_scalars(fields))
    return kept


def _scalars(fields):
    return {
        k: v
        for k, v in fields.items()
        if k in _FIELDS
        and k != "ranges"
        and (
            type(v) is bool
            or type(v) is int
            and -(1 << 63) <= v < (1 << 63)
            or isinstance(v, str)
            and 0 < len(v) <= 96
            and v.isascii()
            and all(c.isalnum() or c in "._:-" for c in v)
        )
    }


def _id(size):
    value = os.urandom(size)
    return value if any(value) else bytes(size - 1) + b"\x01"


_URLSAFE = bytes.maketrans(b"+/", b"-_")


def _alias(value):
    """URL-safe Base64 with padding, without importing the base64 module."""
    return b2a_base64(value, newline=False).translate(_URLSAFE).decode("ascii")


def _now():
    return time.time_ns() // 1000


def _active():
    item = _current.get()
    if item and item[0].pid == os.getpid() and not item[0].closed:
        return item
    return None


def submit(executor, fn, /, *args, **kwargs):
    """Each task must enter its own copy, even with a shared executor."""
    return executor.submit(copy_context().run, fn, *args, **kwargs)


def alias():
    active = _active()
    return active[0].alias if active else None


def file_key(path):
    """Pseudonymous file name for this clone. Linked worktrees agree."""
    active = _active()
    store = active[0].store if active else None
    source = store.source() if store is not None else None
    if not source:
        return None
    import hashlib

    return hashlib.sha256(f"{source}\0{path}".encode()).hexdigest()[:24]


def complete(code):
    active = _active()
    if active:
        call = active[0]
        call.exit_code = code
        with suppress(Exception):
            call.finish()
        return call.alias
    return None


def traceparent():
    active = _active()
    if active:
        return f"00-{active[0].trace_id.hex()}-{active[1].hex()}-01"
    return None


class Invocation:
    alias = None
    exit_code = None
    closed = False
    store = None
    deferred = False

    def __init__(self):
        self.pid = os.getpid()
        self.lock = RLock()
        self.pending = []
        self.sequences = {}
        self.started = time.monotonic_ns()

    def start(self, root, operation, *, native=False, create=True):
        from .settings import resolve, snapshot
        from .store import Store

        self.root = root
        self.directory, resource, context, self.levels = (
            resolve if native else snapshot
        )(root)
        self.trace_id, self.root_id = _id(16), _id(8)
        self.context = context
        self.store = Store(self.directory, resource, context, create=create)
        if not self.store.available:
            return None
        self.args = self.trace_id, operation, _now(), self.root_id
        self.deferred = True
        if operation in (
            "watch",
            "pr.merge",
            "pr.create",
            "git.push",
            "git.fetch",
            "git.pull",
        ):
            self.reserve([])
        return resource.get("warning")

    def reserve(self, batch):
        started = time.monotonic_ns()
        value = self.store.begin(*self.args, batch=batch)
        if value:
            self.alias = _alias(value)
            self.deferred = False
            self.reserve_duration_ns = time.monotonic_ns() - started

    def add(self, record, flush=False):
        with self.lock:
            if (
                self.closed
                or not (self.alias or self.deferred)
                or self.pid != os.getpid()
            ):
                return
            self.pending.append(record)
            if flush or len(self.pending) >= 256:
                batch, self.pending = self.pending, []
                with suppress(Exception):
                    if self.deferred:
                        self.reserve(batch)
                    else:
                        self.store.write(batch)

    def finish(self):
        if self.closed or self.pid != os.getpid():
            return
        with self.lock:
            self.add(
                {
                    "type": "finish",
                    "duration_us": (time.monotonic_ns() - self.started) // 1000,
                    "status": 1 if self.exit_code == 0 else 2,
                    "exit_code": self.exit_code,
                },
                True,
            )
            self.closed = True
            if self.store is not None:
                with suppress(Exception):
                    self.store.close()


@contextmanager
def invocation(root, operation, *, output_mode="text", create=True):
    """Never swallow business errors or repeat a command on capture failure.

    With create false, record only into a store that already exists."""
    call = Invocation()
    warning = None
    with suppress(Exception):
        # Pass the keyword only when it differs, so narrow doubles keep working.
        warning = call.start(
            root,
            operation,
            native=output_mode == "native",
            **({} if create else {"create": False}),
        )
    token = _current.set((call, call.root_id) if call.alias or call.deferred else None)
    try:
        if output_mode != "native":
            event(
                "watch.observation" if operation == "watch.cycle" else "cli.start",
                output_mode=output_mode,
            )
        if warning:
            event("config.warning", severity="warn", code=warning)
        yield call
        if call.exit_code is None:
            call.exit_code = 0
    except SystemExit as exc:
        call.exit_code = (
            exc.code if type(exc.code) is int else int(exc.code is not None)
        )
        raise
    except BaseException as exc:
        code = getattr(exc, "exit_code", 1)
        call.exit_code = code if type(code) is int else 1
        raise
    finally:
        _current.reset(token)
        with suppress(Exception):
            call.finish()


class Span:
    def __init__(self, fields):
        self.fields = fields

    def set(self, **fields):
        self.fields.update(fields)


@contextmanager
def span(operation, *, kind="internal", **fields):
    active = _active()
    handle = Span(fields)
    if not active:
        yield handle
        return
    call, parent = active
    try:
        ident = _id(8)
    except OSError:
        yield handle
        return
    start = time.monotonic_ns()
    row = {
        "type": "span",
        "span_id": ident,
        "parent_span_id": parent,
        "operation": operation,
        "kind": _KINDS.index(kind) if kind in _KINDS else 0,
        "started_us": _now(),
        "duration_us": None,
        "status": 0,
        "outcome": 0,
        "attributes": {},
    }
    call.add(row)
    token = _current.set((call, ident))
    status = 1
    try:
        yield handle
    except BaseException:
        status = 2
        raise
    finally:
        _current.reset(token)
        with suppress(Exception):
            outcome = fields.get("outcome")
            call.add(
                dict(
                    row,
                    duration_us=(time.monotonic_ns() - start) // 1000,
                    status=status,
                    outcome=_OUTCOMES.index(outcome) if outcome in _OUTCOMES else 0,
                    attributes=_attributes(fields),
                )
            )


def event(name, *, severity="info", **fields):
    active = _active()
    if active:
        with suppress(Exception):
            active[0].add(
                {
                    "type": "event",
                    "span_id": active[1],
                    "at_us": _now(),
                    "name": name,
                    "severity": _LEVELS.index(severity),
                    "attributes": _attributes(fields),
                }
            )


def reviewer(agent, *, security):
    """Attach the validated review alias before the deferred root is stored."""
    active = _active()
    if active:
        call = active[0]
        with call.lock:
            if call.deferred and call.args[1] in (
                "pr.review",
                "pr.approve",
                "pr.request-changes",
            ):
                if agent != "unknown":
                    call.context["participant"] = agent
                call.context["role"] = (
                    "pr-security-reviewer" if security else "pr-reviewer"
                )


def work(kind, number, *, observed=False):
    active = _active()
    if (
        active
        and kind in ("pr", "issue")
        and type(number) is int
        and 0 < number < 1 << 63
    ):
        active[0].add(
            {
                "type": "work",
                "work_type": 1 if kind == "pr" else 2,
                "number": number,
                "relationship": 2 if observed else 1,
            }
        )


def heartbeat():
    active = _active()
    if active:
        active[0].add({"type": "heartbeat", "at_us": _now()}, True)


class _Log:
    def _emit(self, severity, name, fields):
        active = _active()
        if not active:
            return
        call, ident = active
        with suppress(Exception):
            component = name.partition(".")[0]
            level = call.levels.get(component, call.levels.get("default", "off"))
            if _LEVELS.index(level) < _LEVELS.index(severity):
                return
            from .segments import append

            with call.lock:
                seq = call.sequences.get(ident, 0) + 1
                call.sequences[ident] = seq
                ref = append(
                    call.directory,
                    trace_id=call.trace_id,
                    span_id=ident,
                    at_us=_now(),
                    component=component,
                    severity=severity,
                    sequence=seq,
                    name=name,
                    fields=fields,
                )
                if ref:
                    segment, offset, length = ref
                    call.add(
                        {
                            "type": "log",
                            "span_id": ident,
                            "segment": segment,
                            "offset": offset,
                            "length": length,
                        }
                    )

    def error(self, name, **fields):
        self._emit("error", name, fields)

    def warn(self, name, **fields):
        self._emit("warn", name, fields)

    def info(self, name, **fields):
        self._emit("info", name, fields)

    def debug(self, name, **fields):
        self._emit("debug", name, fields)

    def trace(self, name, **fields):
        self._emit("trace", name, fields)


log = _Log()


@contextmanager
def cycle():
    """Watch cycles can change experiment tags without changing the CLI count."""
    active = _active()
    if not active:
        yield
        return
    parent = active[0]
    with invocation(parent.root, "watch.cycle", output_mode="internal"):
        event("watch.parent", linked_trace=parent.trace_id.hex())
        yield

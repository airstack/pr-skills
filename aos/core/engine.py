"""One local authority for SDK and JSON callers. No transport or plugin imports."""

import sqlite3
from contextlib import contextmanager
from time import monotonic, time_ns
from uuid import uuid4

import msgspec

from . import repair
from .api import Context, Refused, Request, Result, encode
from .identity import actor_for, guard
from .registry import digest
from .state import Conflict, State
from .tracing import cause

request_decoder = msgspec.json.Decoder(Request)


class Authority:
    def __init__(self, store, registry, caller):
        self.store = store
        self.registry = registry
        store.writer_pin = registry.pin
        self.caller = caller
        self.state = State(store.db, registry.pin)

    def envelope(self, op, payload, **options):
        return {
            "aos": 1,
            "v": 1,
            "fleet": self.state.fleet,
            "epoch": self.state.epoch,
            "caller": self.caller,
            "op": op,
            "payload": payload,
            **options,
        }

    def call(self, op, payload, **options):
        return self.dispatch(encode(self.envelope(op, payload, **options)))

    def plan(self, op, payload):
        return self.dispatch(encode(self.envelope(op, payload)), preview=True)

    def apply(self, document):
        try:
            request = repair.verify(document, self.registry.pin)
        except Refused as exc:
            return Result("refused", str(exc), uuid4(), {})
        return self.dispatch(encode(request), plan=document)

    def provider_call(self, op, payload):
        """Bundled adapters can submit verified observations. Never exposed by RPC."""
        return self.dispatch(encode(self.envelope(op, payload)), provider=True)

    def dispatch(self, raw, *, preview=False, plan=None, provider=False):
        trace = uuid4()
        started = monotonic()
        op = None
        origin = None
        try:
            if len(raw) > 65536:
                raise Refused("request_too_large")
            request = request_decoder.decode(raw)
            if request.cause:
                candidate = request.cause
                if (candidate.depth == 1) != (candidate.root == candidate.parent):
                    raise Refused("invalid_cause")
                origin = candidate
            if request.aos != 1:
                raise Refused("unsupported_envelope")
            op = self.registry.operations.get(request.op)
            if op is None:
                raise Refused("unknown_operation")
            if self.store.readonly and op.kind != "read":
                raise Refused("read_only")
            if op.internal and not provider:
                raise Refused("provider_required")
            if op.v != request.v:
                raise Refused("unsupported_version")
            if (
                str(request.fleet) != self.state.fleet
                or request.epoch != self.state.epoch
            ):
                raise Refused("wrong_fleet_or_epoch")
            if self.state.pin != self.registry.pin:
                raise Refused("writer_pin_mismatch")
            if request.caller != self.caller:
                raise Refused("caller_mismatch")
            if (preview or plan is not None) and not op.repair:
                raise Refused("not_repairable")
            params = self.registry.decoders[op.name].decode(request.payload)
            deadline = started + request.budget_ms / 1000
            try:
                result = self.execute(
                    request, op, params, trace, deadline, preview, plan, provider
                )
            except Conflict:
                # A simultaneous retry may have committed while we planned.
                if not self.state.receipt(self.key(request, op, params)):
                    raise
                result = self.execute(
                    request, op, params, trace, deadline, preview, plan, provider
                )
        except Refused as exc:
            result = Result(
                "refused",
                str(exc),
                trace,
                {"next": {"cmd": exc.next_command}} if exc.next_command else {},
            )
        except Conflict:
            result = Result("conflict", "revision_conflict", trace, {})
        except msgspec.DecodeError:
            result = Result("error", "invalid_input", trace, {})
        except TimeoutError:
            result = Result("unavailable", "deadline", trace, {})
        except OSError:
            result = Result("unavailable", "transport_unavailable", trace, {})
        except sqlite3.Error as exc:
            busy = getattr(exc, "sqlite_errorname", "") in {
                "SQLITE_LOCKED",
                "SQLITE_BUSY",
                "SQLITE_BUSY_SNAPSHOT",
            }
            result = Result(
                "unavailable", "lock_timeout" if busy else "storage_error", trace, {}
            )
        self.record(op, result, started, origin)
        return result

    def key(self, request, op, params):
        return digest(
            [
                self.state.fleet,
                self.state.epoch,
                self.caller.seat,
                op.name,
                op.v,
                request.round,
                request.expect,
                params,
            ]
        )

    def _context(self, state):
        ctx = Context(
            None,
            time_ns() // 1000000,
            state.read,
            state.scan,
            production=getattr(self.store, "production", False),
            repository_id=getattr(self.store, "node", None),
        )
        ctx.epoch = state.epoch
        ctx.fleet = state.fleet
        if ctx.production:
            ctx.watch_root = self.store.directory
        ctx.read_pending = state.pending
        ctx.read_keys = state.keys
        ctx.read_deliveries = state.deliveries
        return ctx

    @contextmanager
    def snapshot(self):
        """One authenticated read for bundled workflows. Release before external I/O."""
        if not self.store.readonly:
            raise Refused("read_only_required")
        with self.state.db as db:
            db.execute("BEGIN")
            state = State(db, self.registry.pin)
            if (state.fleet, state.epoch) != (self.state.fleet, self.state.epoch):
                raise Refused("wrong_fleet_or_epoch")
            if state.pin != self.registry.pin:
                raise Refused("writer_pin_mismatch")
            ctx = self._context(state)
            ctx.actor = actor_for(ctx, self.caller)
            ctx.seat = ctx.get("seat/" + ctx.actor.seat)
            ctx.repository = getattr(self.store, "repository", None)
            yield ctx

    def execute(self, request, op, params, trace, deadline, preview, plan, provider):
        state = self.state
        key = self.key(request, op, params)
        ctx = self._context(state)
        ctx.provider = provider
        # Prepare immutable input from trusted local files outside the snapshot.
        # Recheck the caller under the snapshot before using this input.
        prepared_for = None
        if ctx.production and op.prepare:
            prepared_for = actor_for(self._context(state), self.caller, op.name)
            if prepared_for.role not in op.roles:
                raise Refused("role_denied")
            ctx.prepared = op.prepare(self.store.directory, prepared_for, params)
        with state.db as db:
            db.execute(
                f"PRAGMA busy_timeout={max(0, int((deadline - monotonic()) * 1000))}"
            )
            db.execute("BEGIN")
            if getattr(self, "service_generation", None):
                active = ctx.get("service/watcher") or {}
                if active.get("generation") != self.service_generation:
                    raise Refused("stale_watcher")
            ctx.actor = actor_for(ctx, self.caller, op.name)
            if prepared_for is not None and ctx.actor != prepared_for:
                raise Refused("stale_execution")
            if ctx.actor.role not in op.roles:
                raise Refused("role_denied")
            guard(ctx, op, params)
            receipt = (
                state.receipt(key)
                if op.kind != "read" and op.replay != "resource"
                else None
            )
            if receipt:
                rev, refs, body = receipt
                if refs is None or any(
                    ctx.revision(k) != rev for k in msgspec.json.decode(refs)
                ):
                    raise Refused("intent_superseded")
                # An old grant receipt must never restart the holder's lease clock.
                if op.replay == "verify":
                    return Result(
                        "unknown", "verify_existing_grant", trace, {}, rev, key
                    )
                return Result(
                    "ok", "duplicate", trace, msgspec.json.decode(body), rev, key
                )
            for name, rev in request.expect.items():
                if ctx.revision(name) != rev:
                    raise Conflict
            if op.kind == "transport":
                # Never hold a database snapshot across a blocking wait. The transport
                # revalidates the execution in the delivery or ack transaction.
                db.commit()
                result = op.plan(self, params)
                msgspec.convert(result, op.result)
                return Result(
                    "ok",
                    "delivered"
                    if result.get("delivery")
                    else result.get("result", "idle"),
                    trace,
                    result,
                )
            result = op.plan(ctx, params)
            if monotonic() >= deadline:
                raise TimeoutError
            if op.kind == "read" and result == {} and not ctx.changes and not ctx.wakes:
                return Result("empty", "empty", trace, {})
            try:
                msgspec.convert(result, op.result)
            except msgspec.ValidationError:
                return Result("error", "invalid_plugin_result", trace, {})
            for hook in self.registry.hooks:
                if hook.mode == "project" and (not ctx.changes or op.kind == "read"):
                    continue
                if hook.matches(op.event):
                    changes = ctx.changes.copy()
                    wakes = ctx.wakes.copy()
                    hook.run(ctx, op, params, result.copy())
                    if hook.mode == "project":
                        ctx.derived.update(k for k in ctx.changes if k not in changes)
                        if ctx.wakes != wakes or any(
                            not k.startswith(hook.prefix)
                            and (
                                k not in changes
                                or k not in ctx.changes
                                or changes[k] != ctx.changes[k]
                            )
                            for k in changes.keys() | ctx.changes.keys()
                        ):
                            raise Refused("hook_mutation")
                        continue
                    if ctx.changes != changes or (
                        hook.mode == "check" and ctx.wakes != wakes
                    ):
                        raise Refused("hook_mutation")
            superseded = list(state.superseded(ctx))
        if monotonic() >= deadline:
            raise TimeoutError
        if preview or plan is not None:
            checked = repair.preview(self, request, ctx, result)
            if preview:
                return Result("ok", "preview", trace, checked)
            if checked != plan:
                raise Refused("repair_changed")
        if op.kind == "read":
            if ctx.changes or ctx.wakes:
                raise Refused("query_mutated")
            return Result("ok", "read", trace, result)
        if not ctx.changes:
            return Result("ok", "unchanged", trace, result)
        encoded = encode(result)
        if len(encoded) > (65536 if op.replay == "resource" else 4096):
            raise Refused("result_too_large")
        signals = [
            (
                uuid4(),
                subject,
                scope,
                encode(
                    {
                        "type": "work.pending",
                        "reason": reason,
                        "subject": subject,
                        "root": trace,
                        "at_ms": ctx.now_ms,
                        "key": key,
                    }
                ),
            )
            for scope, reason, subject in sorted(ctx.wakes)
        ]
        rev = state.commit(
            ctx,
            key if op.replay != "resource" else None,
            encoded,
            signals,
            deadline,
            superseded=superseded,
        )
        return Result(
            "pending" if signals else "ok", "committed", trace, result, rev, key
        )

    def record(self, op, result, started, origin):
        history = self.store.history
        if history.path is None:
            return
        if getattr(self, "service_generation", None) and result.code in (
            "read",
            "unchanged",
            "empty",
        ):
            return
        parent = origin or cause.get()
        depth = parent.depth if parent else 0
        operation = str(result.trace)
        root = str(parent.root) if parent else operation
        common = {
            "aos": 1,
            "v": 1,
            "root": root,
            "at_ms": time_ns() // 1000000,
            "fleet": self.state.fleet,
            "epoch": self.state.epoch,
            "producer": self.state.producer,
            "actor": msgspec.to_builtins(self.caller),
            "scope": "fleet",
        }
        rows = [
            dict(
                common,
                id=operation,
                parent=str(parent.parent) if parent else None,
                depth=depth,
                type="operation.received",
                data={"op": op.name if op else "unknown"},
            )
        ]
        if result.code == "committed":
            rows.append(
                dict(
                    common,
                    id=str(uuid4()),
                    parent=operation,
                    depth=depth + 1,
                    type=op.event,
                    data={"rev": result.rev, "key": result.key},
                )
            )
        rows.append(
            dict(
                common,
                id=str(uuid4()),
                parent=operation,
                depth=depth + 1,
                type="operation.completed",
                data={
                    "op": op.name if op else "unknown",
                    "outcome": result.outcome,
                    "code": result.code,
                    "elapsed_us": int((monotonic() - started) * 1e6),
                },
            )
        )
        history.append(rows)

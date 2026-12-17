"""One offline workspace per fleet and capture window. No access to live state."""

import sqlite3
from pathlib import Path
from uuid import UUID, uuid4

import msgspec

from .api import Context, Refused
from .delivery import held_subject
from .history import History
from .identity import check_scope
from .state import read_resource
from .types import Delivery, Signal
from .watcher.timing import eligible_ms


class Store:
    def __init__(self, directory: Path, decode, history=False, *, readonly=False):
        self.directory = directory
        self.decode = decode
        self.production = (directory / "managed").exists()
        self.readonly = readonly
        self.writer_pin = None
        if readonly:
            from .enrollment import inspect

            if self.production:
                self.repository, self.node = inspect(directory)
            self.history = History(None)
            self.db = sqlite3.connect(
                (directory / "state.sqlite").resolve().as_uri() + "?mode=ro", uri=True
            )
            self.db.execute("PRAGMA query_only=ON")
            return
        if self.production:
            from .enrollment import inspect

            self.repository, self.node = inspect(directory)
            self.db = sqlite3.connect(
                (directory / "state.sqlite").as_uri() + "?mode=rw", uri=True
            )
        else:
            directory.mkdir(mode=0o700, exist_ok=True)
            self.db = sqlite3.connect(directory / "state.sqlite")
            if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='enrollment'"
            ).fetchone():
                self.db.close()
                raise Refused("fleet.missing_marker")
        self.history = History(directory / "events.sqlite" if history else None)
        self.history.keep_open = True
        if self.production:
            return
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS fact(
                key TEXT PRIMARY KEY, body BLOB NOT NULL, disputed INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS pending(
                id BLOB PRIMARY KEY, key TEXT UNIQUE NOT NULL, scope TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS by_scope ON pending(scope);
        """)

    def close(self):
        self.history.close()
        self.db.close()

    def apply(self, signal: Signal):
        if self.production:
            raise Refused("capture.offline_only")
        key = signal.key()
        body = msgspec.json.encode(signal)
        with self.db as db:
            created = db.execute(
                "INSERT OR IGNORE INTO fact(key, body) VALUES(?,?)", (key, body)
            ).rowcount
            if created:
                db.execute(
                    "INSERT INTO pending VALUES(?,?,?)",
                    (uuid4().bytes, key, signal.scope()),
                )
                outcome = "created"
            else:
                prior, disputed = db.execute(
                    "SELECT body, disputed FROM fact WHERE key=?", (key,)
                ).fetchone()
                if not disputed and prior == body:
                    outcome = "duplicate"
                else:
                    # Conflicting observations cannot select a recipient.
                    db.execute("UPDATE fact SET disputed=1 WHERE key=?", (key,))
                    db.execute("DELETE FROM pending WHERE key=?", (key,))
                    outcome = "conflict"
        self.history.record(signal.__struct_config__.tag, outcome)
        return outcome

    def _check(self, caller, scope):
        def read(key):
            return read_resource(self.db, key)

        check_scope(Context(None, 0, read, production=self.production), caller, scope)

    def manual(self, caller=None):
        if not self.production:
            return False
        return bool(
            read_resource(self.db, "watch-mode/fleet")[1]
            or (
                caller
                and read_resource(self.db, "watch-mode/execution/" + caller.execution)[
                    1
                ]
            )
        )

    def paused(self, caller):
        if not self.production or caller is None or caller.seat == "operator":
            return False
        seat = msgspec.json.decode(read_resource(self.db, "seat/" + caller.seat)[1])
        selectors = ["fleet", "seat/" + caller.seat]
        if seat.get("lane"):
            selectors.append("lane/" + seat["lane"])
        return any(
            msgspec.json.decode(raw).get("active")
            for selector in selectors
            if (raw := read_resource(self.db, "control/" + selector)[1])
        )

    def wait(self, scope: str, caller=None, *, windows=None, preview=None):
        if caller is not None:
            with self.db as db:
                db.execute("BEGIN")
                if scope == "@self":
                    own = "seat/" + caller.seat
                    self._check(caller, own)
                    scopes = [own]
                    row = msgspec.json.decode(read_resource(db, own)[1])
                    if row["role"] == "coordinator" and row.get("lane"):
                        scopes.append("lane/" + row["lane"])
                    return self._pending(
                        *scopes,
                        paused=self.paused(caller),
                        windows=windows,
                        preview=preview,
                    )
                self._check(caller, scope)
                return self._pending(
                    scope, paused=self.paused(caller), windows=windows, preview=preview
                )
        if scope == "@self":
            raise Refused("bound_seat_required")
        return self._pending(scope)

    def _pending(self, *scopes, paused=False, windows=None, preview=None):
        # Watch previews collect bounded non-mail hints from this same snapshot.
        # Mail has its own priority-ordered preview and receipt protocol.
        hints = []
        ctx = Context(None, 0, lambda key: read_resource(self.db, key))

        def first(scope):
            best = None
            for seq, token, raw in self.db.execute(
                """SELECT pending.rowid, id, body FROM pending JOIN fact USING(key)
                WHERE scope=? AND (?=0 OR key GLOB 'wake/control/*' OR key GLOB 'wake/handoff/*')
                ORDER BY pending.rowid""",
                (scope, paused),
            ):
                signal = self.decode(raw)
                if self.production and held_subject(ctx, signal.subject, signal.reason):
                    continue
                if not windows:
                    return 0, seq, token, signal, scope
                receipt = (
                    ctx.get(signal.subject) if signal.reason == "inbox.unread" else None
                )
                if receipt and receipt.get("state") != "pending":
                    continue
                due = (
                    eligible_ms(signal.reason, signal.at_ms, receipt, *windows)
                    if receipt
                    else 0
                )
                candidate = due, seq, token, signal, scope
                if not best or candidate[:2] < best[:2]:
                    best = candidate
                if not due:
                    if not preview:
                        return candidate
                    if signal.reason != "inbox.unread":
                        hints.append(candidate)
                        if len(hints) >= 16:
                            return best
            return best

        row = min(filter(None, map(first, scopes)), default=None)
        if row:
            due, _, token, signal, scope = row
            if preview and not preview(
                due, paused, sorted(hints, key=lambda h: h[1])[:16]
            ):
                return None
            if self.production:
                epoch = self.db.execute("SELECT epoch FROM authority").fetchone()[0]
                return Delivery(
                    UUID(bytes=token),
                    signal,
                    scope,
                    epoch,
                    ctx.revision(signal.subject),
                )
            return Delivery(UUID(bytes=token), signal, scope)

    def ack(self, scope: str, token: UUID, caller=None):
        with self.db as db:
            db.execute("BEGIN IMMEDIATE")
            if self.production and (
                not self.writer_pin
                or not db.execute(
                    "SELECT 1 FROM authority WHERE pin=?", (self.writer_pin,)
                ).fetchone()
            ):
                raise Refused("writer_pin_mismatch")
            if self.production and (not caller or caller.seat == "operator"):
                raise Refused("bound_seat_required")
            if scope is None:
                row = db.execute(
                    "SELECT scope FROM pending WHERE id=?", (token.bytes,)
                ).fetchone()
                if not row:
                    return "unchanged"
                scope = row[0]
            if caller is not None:
                self._check(caller, scope)
            if self.production:
                item = db.execute(
                    "SELECT body FROM pending JOIN fact USING(key) WHERE id=? AND scope=?",
                    (token.bytes, scope),
                ).fetchone()
                if item:
                    signal = self.decode(item[0])
                    ctx = Context(None, 0, lambda key: read_resource(db, key))
                    if held_subject(ctx, signal.subject, signal.reason) or (
                        self.paused(caller)
                        and not signal.subject.startswith(("control/", "handoff/"))
                    ):
                        raise Refused("delivery_held")
            removed = db.execute(
                "DELETE FROM pending WHERE scope=? AND id=? RETURNING key",
                (scope, token.bytes),
            ).fetchone()
            if removed and removed[0].startswith("wake/"):
                db.execute("DELETE FROM fact WHERE key=?", removed)
        outcome = "acked" if removed else "unchanged"
        self.history.record("delivery.ack", outcome)
        return outcome

    def counts(self):
        return dict(
            self.db.execute("""
            SELECT CASE WHEN instr(scope,'/') THEN substr(scope,1,instr(scope,'/')-1) ELSE scope END, count(*) FROM pending GROUP BY 1
        """)
        )

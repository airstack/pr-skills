"""Bounded SQLite event backend for scoped observability (§§3,6).

One Store instance covers one trace. Writes are best effort: failures increment
an internal loss counter and never propagate to the caller.
"""

from __future__ import annotations

import os
import time

# The sqlite3 package adds Python wrappers, date adapters and collections.abc
# on every native call. The store uses only the C connection API.
try:
    import _sqlite3 as sqlite3
except ImportError:
    import sqlite3

from .files import prepare
from .settings import version_tuple

# Change kinds (§3)
_UPSERT = 1
_TOMBSTONE = 2

# Entity type codes for the changes table
_E_TRACE = 1
_E_SPAN = 2
_E_EVENT = 3
_E_WORK = 4
_E_LOG = 5

_MAX_BUFFER = 256
_BUSY_MS = 2
_MAX_LOCK_MS = 10
_RETENTION_US = 24 * 3_600_000_000  # 24 hours in microseconds
_MAX_BYTES = 128 * 1024 * 1024  # 128 MiB

_SCHEMA = """\
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS meta(
    k TEXT PRIMARY KEY, v TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS strings(
    id INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT UNIQUE NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS versions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, version TEXT UNIQUE NOT NULL,
    major INTEGER, minor INTEGER, patch INTEGER, stage INTEGER, revision INTEGER
) STRICT;
CREATE TABLE IF NOT EXISTS resources(
    id INTEGER PRIMARY KEY AUTOINCREMENT, aos_version_id INTEGER NOT NULL,
    skills_version_id INTEGER NOT NULL, event_tag_id INTEGER NOT NULL,
    machine_id INTEGER, policy_hash BLOB, plugin_hash BLOB
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS resource_uniq ON resources(
    aos_version_id, skills_version_id, event_tag_id, COALESCE(machine_id, 0));
CREATE TABLE IF NOT EXISTS contexts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, participant_id INTEGER, role_id INTEGER,
    skill_id INTEGER, lane_id INTEGER, harness_id INTEGER,
    session_id INTEGER, worktree_id INTEGER
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS context_uniq ON contexts(
    COALESCE(participant_id, 0), COALESCE(role_id, 0), COALESCE(skill_id, 0),
    COALESCE(lane_id, 0), COALESCE(harness_id, 0),
    COALESCE(session_id, 0), COALESCE(worktree_id, 0));
CREATE TABLE IF NOT EXISTS traces(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id BLOB UNIQUE NOT NULL CHECK(length(trace_id)=16),
    alias BLOB UNIQUE NOT NULL CHECK(length(alias)=6),
    resource_id INTEGER NOT NULL, context_id INTEGER,
    operation_id INTEGER NOT NULL, started_us INTEGER NOT NULL,
    duration_us INTEGER, status INTEGER, exit_code INTEGER,
    last_seen_us INTEGER
) STRICT;
CREATE TABLE IF NOT EXISTS retired_aliases(alias BLOB PRIMARY KEY) STRICT, WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS traces_age ON traces(started_us);
CREATE INDEX IF NOT EXISTS traces_resource ON traces(resource_id);
CREATE INDEX IF NOT EXISTS traces_context ON traces(context_id);
CREATE INDEX IF NOT EXISTS traces_operation ON traces(operation_id);
CREATE INDEX IF NOT EXISTS contexts_session ON contexts(session_id);
CREATE INDEX IF NOT EXISTS resources_tag ON resources(event_tag_id,aos_version_id);
CREATE VIEW IF NOT EXISTS trace_summary AS
 SELECT t.id,hex(t.trace_id) AS trace_id, o.value AS operation, a.version AS aos_version,
 s.version AS skills_version, tag.value AS event_tag,t.started_us,t.duration_us,t.exit_code
 FROM traces t JOIN strings o ON o.id=t.operation_id JOIN resources r ON r.id=t.resource_id
 JOIN versions a ON a.id=r.aos_version_id JOIN versions s ON s.id=r.skills_version_id
 JOIN strings tag ON tag.id=r.event_tag_id;
CREATE INDEX IF NOT EXISTS traces_started ON traces(started_us);
CREATE TABLE IF NOT EXISTS spans(
    id INTEGER PRIMARY KEY AUTOINCREMENT, trace_key INTEGER NOT NULL,
    span_id BLOB NOT NULL CHECK(length(span_id)=8), parent_span_id BLOB,
    operation_id INTEGER NOT NULL, kind INTEGER NOT NULL,
    started_us INTEGER NOT NULL, duration_us INTEGER,
    status INTEGER, outcome INTEGER, code_id INTEGER,
    input_bytes INTEGER, output_bytes INTEGER, attributes TEXT,
    UNIQUE(trace_key, span_id)
) STRICT;
CREATE INDEX IF NOT EXISTS spans_trace ON spans(trace_key);
CREATE INDEX IF NOT EXISTS spans_outcome ON spans(outcome)
    WHERE outcome IS NOT NULL AND outcome != 0;
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY AUTOINCREMENT, span_key INTEGER NOT NULL,
    at_us INTEGER NOT NULL, type_id INTEGER NOT NULL,
    severity INTEGER NOT NULL, code_id INTEGER, attributes TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS events_span ON events(span_key, at_us);
CREATE TABLE IF NOT EXISTS trace_work(
    trace_key INTEGER, work_type INTEGER, number INTEGER, relationship INTEGER,
    PRIMARY KEY(trace_key, work_type, number, relationship)
) STRICT, WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS work_lookup ON trace_work(
    work_type, number, relationship, trace_key);
CREATE TABLE IF NOT EXISTS log_refs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, span_key INTEGER NOT NULL,
    segment TEXT NOT NULL, offset INTEGER NOT NULL, length INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS log_refs_span ON log_refs(span_key);
CREATE TABLE IF NOT EXISTS changes(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, entity INTEGER NOT NULL,
    entity_key INTEGER NOT NULL, change INTEGER NOT NULL, at_us INTEGER NOT NULL
) STRICT;
INSERT OR IGNORE INTO meta(k, v) VALUES('schema', '1');
INSERT OR IGNORE INTO meta(k, v)
    VALUES('source', lower(hex(randomblob(16))));
INSERT OR IGNORE INTO meta(k, v)
    VALUES('generation', lower(hex(randomblob(4))));
INSERT OR IGNORE INTO meta(k, v) VALUES('floor', '0');
COMMIT;
"""


def _now_us() -> int:
    return time.time_ns() // 1000


def _str_id(db: sqlite3.Connection, value: str | None) -> int | None:
    """Intern a string; return its id or None for missing values."""
    if not isinstance(value, str):
        return None
    row = db.execute("SELECT id FROM strings WHERE value=?", (value,)).fetchone()
    if row:
        return row[0]
    db.execute("INSERT OR IGNORE INTO strings(value) VALUES(?)", (value,))
    return db.execute("SELECT id FROM strings WHERE value=?", (value,)).fetchone()[0]


def _ver_id(db: sqlite3.Connection, text: str | None) -> int | None:
    """Intern a version string with parsed tuple; return its id or None."""
    if not isinstance(text, str):
        return None
    row = db.execute("SELECT id FROM versions WHERE version=?", (text,)).fetchone()
    if row:
        return row[0]
    t = version_tuple(text)
    db.execute(
        "INSERT OR IGNORE INTO versions(version, major, minor, patch, stage, revision)"
        " VALUES(?,?,?,?,?,?)",
        (text, *(t if t else (None, None, None, None, None))),
    )
    return db.execute("SELECT id FROM versions WHERE version=?", (text,)).fetchone()[0]


class Store:
    """Write events for one trace. Fail soft on all SQLite and OS errors."""

    def __init__(
        self,
        directory: str | os.PathLike,
        resource: dict,
        context: dict,
        create: bool = True,
    ):
        self._db: sqlite3.Connection | None = None
        self._resource_id: int = 0
        self._context_id: int | None = None
        self._trace_key: int | None = None
        self._root_span_key: int | None = None
        self._buffer: list[dict] = []
        self.losses: int = 0
        self._reported = 0
        self._source = None
        self.busy = 0
        self.directory = os.fspath(directory)
        self.wait_ns = 0
        self._open(self.directory, resource, context, create)

    # -- setup ----------------------------------------------------------------

    @property
    def available(self):
        return self._db is not None

    def source(self) -> str | None:
        """The store's random identity. Cached for the invocation."""
        if self._db is None:
            return None
        if self._source is None:
            try:
                row = self._db.execute("SELECT v FROM meta WHERE k='source'").fetchone()
                self._source = row[0] if row else ""
            except sqlite3.Error:
                return None
        return self._source or None

    def _open(
        self,
        directory: str | os.PathLike,
        resource: dict,
        context: dict,
        create: bool = True,
    ) -> None:
        db = None
        try:
            path = os.path.join(directory, "events.sqlite")
            if not create and not os.path.isfile(path):
                raise OSError("No events store")
            prepare(directory)
            if create:
                target = str(path)
            else:
                from pathlib import Path

                target = Path(path).resolve().as_uri() + "?mode=rw"
            db = sqlite3.connect(
                target,
                uri=not create,
                isolation_level=None,
                timeout=0.002,
                check_same_thread=False,
            )
            db.execute(f"PRAGMA busy_timeout={_BUSY_MS}")
            db.execute("PRAGMA trusted_schema=OFF")
            if not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                if not create:
                    raise ValueError("Uninitialized events store")
                db.executescript(_SCHEMA)
            elif (
                db.execute("SELECT v FROM meta WHERE k='schema'").fetchone() != ("1",)
                or not db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='traces' AND type='table'"
                ).fetchone()
            ):
                raise ValueError("Unsupported events format")
            db.execute("PRAGMA synchronous=NORMAL")
            self._db = db
            self._resource = resource
            self._context = context
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            if db is not None:
                db.close()
            self._db = None

    def _setup_resource(self, r: dict) -> int:
        db = self._db
        av = _ver_id(db, r.get("aos_version")) or _ver_id(db, "unknown") or 0
        sv = _ver_id(db, r.get("skills_version")) or _ver_id(db, "unknown") or 0
        ev = _str_id(db, r.get("event_tag") or "default") or 0
        mi = _str_id(db, r.get("machine"))
        query = (
            (
                "SELECT id FROM resources WHERE aos_version_id=?"
                " AND skills_version_id=? AND event_tag_id=?"
                " AND COALESCE(machine_id,0)=COALESCE(?,0)"
            ),
            (av, sv, ev, mi),
        )
        row = db.execute(*query).fetchone()
        if row:
            return row[0]
        db.execute(
            "INSERT OR IGNORE INTO resources"
            "(aos_version_id, skills_version_id, event_tag_id, machine_id)"
            " VALUES(?,?,?,?)",
            (av, sv, ev, mi),
        )
        return db.execute(*query).fetchone()[0]

    def _setup_context(self, c: dict) -> int | None:
        if not c:
            return None
        db = self._db
        p = _str_id(db, c.get("participant"))
        ro = _str_id(db, c.get("role"))
        sk = _str_id(db, c.get("skill"))
        la = _str_id(db, c.get("lane"))
        ha = _str_id(db, c.get("harness"))
        se = _str_id(db, c.get("session"))
        wt = _str_id(db, c.get("worktree"))
        if not any([p, ro, sk, la, ha, se, wt]):
            return None
        query = (
            (
                "SELECT id FROM contexts WHERE"
                " COALESCE(participant_id,0)=COALESCE(?,0)"
                " AND COALESCE(role_id,0)=COALESCE(?,0)"
                " AND COALESCE(skill_id,0)=COALESCE(?,0)"
                " AND COALESCE(lane_id,0)=COALESCE(?,0)"
                " AND COALESCE(harness_id,0)=COALESCE(?,0)"
                " AND COALESCE(session_id,0)=COALESCE(?,0)"
                " AND COALESCE(worktree_id,0)=COALESCE(?,0)"
            ),
            (p, ro, sk, la, ha, se, wt),
        )
        row = db.execute(*query).fetchone()
        if row:
            return row[0]
        db.execute(
            "INSERT OR IGNORE INTO contexts"
            "(participant_id,role_id,skill_id,lane_id,harness_id,session_id,worktree_id)"
            " VALUES(?,?,?,?,?,?,?)",
            (p, ro, sk, la, ha, se, wt),
        )
        return db.execute(*query).fetchone()[0]

    # -- public API -----------------------------------------------------------

    def begin(
        self,
        trace_id: bytes,
        operation: str,
        started_us: int,
        root_id: bytes,
        batch=(),
    ) -> bytes | None:
        """Insert trace and root span. Return 6-byte alias or None."""
        if self._db is None:
            return None
        db = self._db
        try:
            now = _now_us()
            batch = _prepare(batch)
            busy = False
            for _ in range(3):
                alias = os.urandom(6)
                # Base64url index 62 renders as "-" and starts a CLI option.
                while alias[0] >> 2 == 62:
                    alias = os.urandom(6)
                try:
                    self._acquire()
                    if self._resource.get("repository"):
                        db.execute(
                            "INSERT OR IGNORE INTO meta(k,v) VALUES('repository',?)",
                            (self._resource["repository"],),
                        )
                    self._resource_id = self._setup_resource(self._resource)
                    self._context_id = self._setup_context(self._context)
                    op_id = _str_id(db, operation)
                    if db.execute(
                        "SELECT 1 FROM retired_aliases WHERE alias=? UNION ALL SELECT 1 FROM traces WHERE alias=?",
                        (alias, alias),
                    ).fetchone():
                        db.execute("ROLLBACK")
                        continue
                    db.execute(
                        "INSERT INTO traces(trace_id, alias, resource_id, context_id,"
                        " operation_id, started_us, last_seen_us)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (
                            trace_id,
                            alias,
                            self._resource_id,
                            self._context_id,
                            op_id,
                            started_us,
                            now,
                        ),
                    )
                    trace_key = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                    cur = db.execute(
                        "INSERT INTO spans(trace_key, span_id, parent_span_id,"
                        " operation_id, kind, started_us) VALUES(?,?,NULL,?,0,?)",
                        (trace_key, root_id, op_id, started_us),
                    )
                    span_key = cur.lastrowid
                    db.execute(
                        "INSERT INTO changes(entity,entity_key,change,at_us)"
                        " VALUES(?,?,?,?)",
                        (_E_TRACE, trace_key, _UPSERT, now),
                    )
                    db.execute(
                        "INSERT INTO changes(entity,entity_key,change,at_us)"
                        " VALUES(?,?,?,?)",
                        (_E_SPAN, span_key, _UPSERT, now),
                    )
                    self._trace_key = trace_key
                    self._root_span_key = span_key
                    self._commit(batch, now)
                    return alias
                except sqlite3.IntegrityError:
                    _rollback(db)
                    self._trace_key = self._root_span_key = None
                    break  # trace_id conflict is not a retriable error
                except sqlite3.OperationalError:
                    _rollback(db)
                    self._trace_key = self._root_span_key = None
                    if not busy:
                        busy = True
                        continue
                    break
        except (sqlite3.Error, OSError):
            pass
        self.losses += len(batch) + 1
        return None

    def write(self, records: list[dict]) -> None:
        """Buffer records. Flush automatically when the buffer is full."""
        if self._db is None or self._trace_key is None:
            return
        if any(r.get("type") == "heartbeat" for r in records):
            self.wait_ns = 0
        self._buffer.extend(records)
        if len(self._buffer) >= _MAX_BUFFER or any(
            r.get("type") == "heartbeat" for r in records
        ):
            self._flush()

    def _acquire(self):
        remaining = max(0, _MAX_LOCK_MS - self.wait_ns // 1_000_000)
        self._db.execute(f"PRAGMA busy_timeout={min(5, remaining)}")
        start = time.monotonic_ns()
        try:
            self._db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                self.busy += 1
            raise
        finally:
            self.wait_ns += time.monotonic_ns() - start

    def close(self) -> None:
        """Flush remaining buffer and close the database connection."""
        if self._db is None:
            return
        while self._buffer:
            self._flush()
        try:
            self._prune()
        except sqlite3.Error:
            _rollback(self._db)
        try:
            self._db.close()
        except sqlite3.Error:
            pass
        self._db = None
        if os.path.isdir(os.path.join(self.directory, "logs")):
            from .segments import expire

            expire(self.directory)

    # -- internal flush -------------------------------------------------------

    def _prune(self):
        # Advance the cursor floor with deletes so stale consumers resync.
        db = self._db
        now = _now_us()
        oldest = db.execute("SELECT min(started_us) FROM traces").fetchone()[0]
        pages = (
            db.execute("PRAGMA page_count").fetchone()[0]
            - db.execute("PRAGMA freelist_count").fetchone()[0]
        )
        full = pages * db.execute("PRAGMA page_size").fetchone()[0] >= _MAX_BYTES
        if oldest is None or (oldest > now - _RETENTION_US and not full):
            return
        victims = db.execute(
            """SELECT id FROM traces WHERE id != ? AND
           (? OR started_us<?) AND (duration_us IS NOT NULL OR last_seen_us<?)
           ORDER BY started_us LIMIT 16""",
            (self._trace_key or 0, full, now - _RETENTION_US, now - 120_000_000),
        ).fetchall()
        if not victims:
            return
        self._acquire()
        for (key,) in victims:
            if not db.execute(
                "SELECT 1 FROM traces WHERE id=? AND (duration_us IS NOT NULL OR last_seen_us<?)",
                (key, now - 120_000_000),
            ).fetchone():
                continue
            db.execute(
                "INSERT OR IGNORE INTO retired_aliases SELECT alias FROM traces WHERE id=?",
                (key,),
            )
            for table in ("events", "log_refs"):
                db.execute(
                    f"DELETE FROM {table} WHERE span_key IN (SELECT id FROM spans WHERE trace_key=?)",
                    (key,),
                )
            db.execute("DELETE FROM spans WHERE trace_key=?", (key,))
            db.execute("DELETE FROM trace_work WHERE trace_key=?", (key,))
            db.execute("DELETE FROM traces WHERE id=?", (key,))
            db.execute(
                "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
                (_E_TRACE, key, _TOMBSTONE, now),
            )
        # Only retire the prefix that actually expired. A current reader can
        # consume tombstones incrementally even after a full day of writes.
        # Inspect a bounded prefix, even for a very large feed. At capacity,
        # retain at least the newest half of this page for live collectors.
        prefix = db.execute(
            "SELECT seq,at_us FROM changes ORDER BY seq LIMIT 1024"
        ).fetchall()
        cutoff = None
        for index, (seq, at) in enumerate(prefix):
            if at >= now - _RETENTION_US and not (
                full and len(prefix) == 1024 and index < 512
            ):
                break
            cutoff = seq
        if cutoff:
            db.execute("UPDATE meta SET v=? WHERE k='floor'", (str(cutoff),))
            db.execute("DELETE FROM changes WHERE seq<=?", (cutoff,))
        db.execute("COMMIT")

    def _flush(self) -> None:
        if not self._buffer or self._db is None or self._trace_key is None:
            return
        batch = _prepare(self._buffer[:_MAX_BUFFER])
        self._buffer = self._buffer[_MAX_BUFFER:]
        retries = 1
        while True:
            try:
                self._write_batch(batch)
                return
            except sqlite3.OperationalError:
                if retries <= 0:
                    self.losses += len(batch)
                    return
                retries -= 1
            except (sqlite3.Error, OSError):
                self.losses += len(batch)
                return

    def _write_batch(self, batch: list[dict]) -> None:
        db = self._db
        self._acquire()
        try:
            self._commit(batch, _now_us())
        except BaseException:
            _rollback(db)
            raise

    def _commit(self, batch, now):
        missing = self._records(batch, now)
        delta = self.losses - self._reported + missing
        if delta:
            self._db.execute(
                "INSERT INTO meta(k,v) VALUES('lost_records',?) "
                "ON CONFLICT(k) DO UPDATE SET v=CAST(v AS INTEGER)+excluded.v",
                (str(delta),),
            )
        self._db.execute("COMMIT")
        self.losses += missing
        self._reported = self.losses

    def _records(self, batch, now):
        missing = 0
        db = self._db
        tk = self._trace_key
        for rec in batch:
            rtype = rec.get("type")
            if rtype == "span":
                _do_span(db, tk, rec, now)
            elif rtype == "event":
                missing += _do_event(db, tk, rec, now)
            elif rtype == "work":
                _do_work(db, tk, rec, now)
            elif rtype == "heartbeat":
                _do_heartbeat(db, tk, rec, now)
            elif rtype == "finish":
                _do_finish(db, tk, rec, now, self._root_span_key)
            elif rtype == "log":
                missing += _do_log(db, tk, rec, now)
        return missing


# -- record writers (module-level for clarity) --------------------------------


def _prepare(batch):
    # Serialize and coalesce span starts/finishes before taking the writer lock.
    result = []
    spans = {}
    for rec in batch:
        if rec.get("type") in ("event", "span"):
            attrs = rec.get("attributes")
            if attrs:
                import json

                rec = dict(rec, attributes=json.dumps(attrs))
            else:
                rec = dict(rec, attributes=None)
        if rec.get("type") == "span":
            key = rec["span_id"]
            if key in spans:
                result[spans[key]] = rec
                continue
            spans[key] = len(result)
        result.append(rec)
    return result


def _do_span(db: sqlite3.Connection, trace_key: int, rec: dict, now: int) -> None:
    op_id = _str_id(db, rec.get("operation"))
    db.execute(
        "INSERT INTO spans"
        "(trace_key,span_id,parent_span_id,operation_id,kind,"
        " started_us,duration_us,status,outcome,attributes)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(trace_key,span_id) DO UPDATE SET"
        " duration_us=excluded.duration_us, status=excluded.status,"
        " outcome=excluded.outcome, attributes=excluded.attributes",
        (
            trace_key,
            rec["span_id"],
            rec.get("parent_span_id"),
            op_id,
            rec.get("kind", 0),
            rec["started_us"],
            rec.get("duration_us"),
            rec.get("status"),
            rec.get("outcome"),
            rec.get("attributes"),
        ),
    )
    span_key = db.execute(
        "SELECT id FROM spans WHERE trace_key=? AND span_id=?",
        (trace_key, rec["span_id"]),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
        (_E_SPAN, span_key, _UPSERT, now),
    )


def _do_event(db: sqlite3.Connection, trace_key: int, rec: dict, now: int) -> int:
    row = db.execute(
        "SELECT id FROM spans WHERE trace_key=? AND span_id=?",
        (trace_key, rec["span_id"]),
    ).fetchone()
    if not row:
        return 1
    span_key = row[0]
    type_id = _str_id(db, rec.get("name"))
    cur = db.execute(
        "INSERT INTO events(span_key,at_us,type_id,severity,attributes)"
        " VALUES(?,?,?,?,?)",
        (
            span_key,
            rec["at_us"],
            type_id,
            rec.get("severity", 0),
            rec.get("attributes"),
        ),
    )
    db.execute(
        "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
        (_E_EVENT, cur.lastrowid, _UPSERT, now),
    )
    return 0


def _do_work(db: sqlite3.Connection, trace_key: int, rec: dict, now: int) -> None:
    db.execute(
        "INSERT OR IGNORE INTO trace_work(trace_key,work_type,number,relationship)"
        " VALUES(?,?,?,?)",
        (trace_key, rec["work_type"], rec["number"], rec["relationship"]),
    )
    db.execute(
        "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
        (_E_WORK, trace_key, _UPSERT, now),
    )


def _do_heartbeat(db: sqlite3.Connection, trace_key: int, rec: dict, now: int) -> None:
    at = rec.get("at_us", now)
    db.execute("UPDATE traces SET last_seen_us=? WHERE id=?", (at, trace_key))
    db.execute(
        "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
        (_E_TRACE, trace_key, _UPSERT, at),
    )


def _do_finish(
    db: sqlite3.Connection,
    trace_key: int,
    rec: dict,
    now: int,
    root_span_key: int | None,
) -> None:
    db.execute(
        "UPDATE traces SET duration_us=?,status=?,exit_code=?,last_seen_us=?"
        " WHERE id=?",
        (
            rec.get("duration_us"),
            rec.get("status"),
            rec.get("exit_code"),
            now,
            trace_key,
        ),
    )
    db.execute(
        "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
        (_E_TRACE, trace_key, _UPSERT, now),
    )
    if root_span_key is not None:
        db.execute(
            "UPDATE spans SET duration_us=?,status=? WHERE id=?",
            (rec.get("duration_us"), rec.get("status"), root_span_key),
        )
        db.execute(
            "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
            (_E_SPAN, root_span_key, _UPSERT, now),
        )


def _do_log(db: sqlite3.Connection, trace_key: int, rec: dict, now: int) -> int:
    row = db.execute(
        "SELECT id FROM spans WHERE trace_key=? AND span_id=?",
        (trace_key, rec["span_id"]),
    ).fetchone()
    if not row:
        return 1
    span_key = row[0]
    cur = db.execute(
        "INSERT INTO log_refs(span_key,segment,offset,length) VALUES(?,?,?,?)",
        (span_key, rec["segment"], rec["offset"], rec["length"]),
    )
    db.execute(
        "INSERT INTO changes(entity,entity_key,change,at_us) VALUES(?,?,?,?)",
        (_E_LOG, cur.lastrowid, _UPSERT, now),
    )
    return 0


def _rollback(db: sqlite3.Connection) -> None:
    try:
        db.execute("ROLLBACK")
    except sqlite3.Error:
        pass

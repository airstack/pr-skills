"""Optional, bounded diagnostics. Delivery never reads this store.

Writes are best effort and happen after the state commit. A failed write
increments ``dropped`` and becomes a known gap on the next successful write.
A missing record is never evidence that an action did not happen.
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from collections import Counter
from contextlib import closing
from pathlib import Path

DATA_KEYS = frozenset(
    {"op", "code", "rev", "elapsed_us", "writes", "wakes", "outcome", "key"}
)
NIL = str(uuid.UUID(int=0))
MAX_TEXT = 64
MAX_DEPTH = 32
BATCH = 1000
_TYPE = re.compile(r"[a-z][a-z0-9_.-]{0,95}")
_DIGEST = re.compile(r"[0-9a-f]{16,64}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v);
CREATE TABLE IF NOT EXISTS atom(id INTEGER PRIMARY KEY, v TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS entry(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id BLOB UNIQUE NOT NULL,
    root BLOB NOT NULL, parent BLOB, depth INTEGER NOT NULL,
    type INTEGER NOT NULL, at_ms INTEGER NOT NULL, saved_ms INTEGER NOT NULL,
    fleet BLOB NOT NULL, epoch INTEGER NOT NULL, producer BLOB NOT NULL,
    seat INTEGER NOT NULL, execution INTEGER NOT NULL, scope INTEGER NOT NULL,
    data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS entry_root ON entry(root);
CREATE TABLE IF NOT EXISTS gap(
    before INTEGER NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL,
    at_ms INTEGER NOT NULL);
INSERT OR IGNORE INTO meta VALUES('generation', lower(hex(randomblob(4))));
INSERT OR IGNORE INTO meta VALUES('floor', 0);
INSERT OR IGNORE INTO meta VALUES('clear_ms', 0);
"""

READ = """
SELECT e.seq, e.id, e.root, e.parent, e.depth, t.v, e.at_ms, e.fleet, e.epoch,
       e.producer, s.v, x.v, c.v, e.data
FROM entry e JOIN atom t ON t.id=e.type JOIN atom s ON s.id=e.seat
     JOIN atom x ON x.id=e.execution JOIN atom c ON c.id=e.scope
"""


class StaleCursor(ValueError):
    """The cursor belongs to a cleared generation or a pruned range."""


def _now():
    return time.time_ns() // 1_000_000


def _text(value, limit=MAX_TEXT):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("bounded string expected")
    return value


def _int(value):
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError("integer expected")
    return value


def _uuid(value):
    return uuid.UUID(_text(value, 36)).bytes


def _data(data):
    if not isinstance(data, dict):
        raise TypeError("data must be an object")
    kept = {}
    for name in sorted(DATA_KEYS.intersection(data)):
        value = data[name]
        if name == "key" and not (isinstance(value, str) and _DIGEST.fullmatch(value)):
            value = hashlib.blake2b(str(value).encode(), digest_size=16).hexdigest()
        kept[name] = value if type(value) is int else _text(value)
    return json.dumps(kept, separators=(",", ":"))


def _row(event):
    """Validate one wire event. Unknown data keys are dropped, never stored."""
    if event.get("aos") != 1 or event.get("v") != 1:
        raise ValueError("unsupported version")
    id_, root = _uuid(event["id"]), _uuid(event["root"])
    parent = None if event["parent"] is None else _uuid(event["parent"])
    depth = _int(event["depth"])
    if not 0 <= depth <= MAX_DEPTH or (parent is None) != (depth == 0):
        raise ValueError("bad depth")
    if parent is None and root != id_:
        raise ValueError("a root event is its own root")
    if not _TYPE.fullmatch(_text(event["type"], 96)):
        raise ValueError("bad type")
    actor = event["actor"]
    return (
        id_,
        root,
        parent,
        depth,
        event["type"],
        _int(event["at_ms"]),
        _uuid(event["fleet"]),
        _int(event["epoch"]),
        _uuid(event["producer"]),
        _text(actor["seat"]),
        _text(actor["execution"]),
        _text(event["scope"], 128),
        _data(event["data"]),
    )


def _wire(row):
    seq, id_, root, parent, depth, type_, at_ms, fleet, epoch = row[:9]
    producer, seat, execution, scope, data = row[9:]
    return {
        "aos": 1,
        "v": 1,
        "seq": seq,
        "id": str(uuid.UUID(bytes=id_)),
        "root": str(uuid.UUID(bytes=root)),
        "parent": None if parent is None else str(uuid.UUID(bytes=parent)),
        "depth": depth,
        "type": type_,
        "at_ms": at_ms,
        "fleet": str(uuid.UUID(bytes=fleet)),
        "epoch": epoch,
        "producer": str(uuid.UUID(bytes=producer)),
        "actor": {"seat": seat, "execution": execution},
        "scope": scope,
        "data": json.loads(data),
    }


def _scope_tag(fleet, epoch, producer):
    text = f"{fleet}|{epoch}|{producer}"
    return hashlib.blake2b(text.encode(), digest_size=4).hexdigest()


class History:
    def __init__(
        self,
        path,
        *,
        max_bytes=134_217_728,
        retention_hours=24,
        reserve_bytes=536_870_912,
    ):
        self.path = path
        self.max_bytes = max_bytes
        self.retention_ms = int(retention_hours * 3_600_000)
        self.reserve_bytes = reserve_bytes
        self.dropped = 0
        self._unnoted = Counter()
        self._writer = None
        self._identity = None
        self.keep_open = False
        self._ready = False

    # -- writing ---------------------------------------------------------

    def record(self, event: str, outcome: str):
        """Compatibility wrapper: one root event with only an outcome."""
        id_ = str(uuid.uuid4())
        self.append(
            [
                {
                    "aos": 1,
                    "v": 1,
                    "id": id_,
                    "root": id_,
                    "parent": None,
                    "depth": 0,
                    "type": event,
                    "at_ms": _now(),
                    "fleet": NIL,
                    "epoch": 0,
                    "producer": NIL,
                    "actor": {"seat": "", "execution": ""},
                    "scope": "",
                    "data": {"outcome": outcome},
                }
            ]
        )

    def append(self, events: list[dict]) -> int:
        """Store valid events best effort. Never raises. Returns rows stored."""
        if self.path is None or not events:
            return 0
        rows = []
        for event in events:
            try:
                rows.append(_row(event))
            except (KeyError, TypeError, ValueError, AttributeError):
                self._drop("invalid")
        if not rows:
            return 0
        try:
            if shutil.disk_usage(os.path.dirname(self.path) or ".").free < (
                self.reserve_bytes
            ):
                self._drop("reserve", len(rows))
                return 0
            db = self._connection()
            try:
                stored = self._insert(db, rows)
                self._bound(db)
            finally:
                if not self.keep_open:
                    self.close()
            return stored
        except (sqlite3.Error, OSError):
            self.close()
            self._ready = False  # recreate the schema if the file was replaced
            self._drop("error", len(rows))
            return 0

    def close(self):
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    def _connection(self):
        if self._writer is not None:
            try:
                info = os.stat(self.path)
                if self._identity == (info.st_dev, info.st_ino):
                    return self._writer
            except FileNotFoundError:
                pass
            self.close()
            self._ready = False
        self._writer = self._connect(timeout=0)
        info = os.stat(self.path)
        self._identity = (info.st_dev, info.st_ino)
        return self._writer

    def _drop(self, reason, count=1):
        self.dropped += count
        self._unnoted[reason] += count

    def _connect(self, timeout):
        db = sqlite3.connect(self.path, timeout=timeout, isolation_level=None)
        db.execute("PRAGMA synchronous=OFF")  # disposable: a crash may lose rows
        if not self._ready or os.path.getsize(self.path) == 0:
            if not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                db.execute("PRAGMA auto_vacuum=INCREMENTAL")  # before any table
            db.executescript(SCHEMA)
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='last_use'"
            ).fetchone():
                # Pruning removes a prefix, so only the last use matters.
                db.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS last_use(id INTEGER PRIMARY KEY, seq INTEGER NOT NULL);
                    CREATE INDEX IF NOT EXISTS last_seq ON last_use(seq);
                    INSERT OR REPLACE INTO last_use
                        SELECT id,max(seq) FROM (
                            SELECT type AS id,seq FROM entry UNION ALL
                            SELECT seat,seq FROM entry UNION ALL
                            SELECT execution,seq FROM entry UNION ALL
                            SELECT scope,seq FROM entry) GROUP BY id;
                    DELETE FROM atom WHERE id NOT IN (SELECT id FROM last_use);
                    COMMIT;
                """)
            self._ready = True
        return db

    def _insert(self, db, rows):
        now = _now()
        db.execute("BEGIN IMMEDIATE")
        try:
            clear_ms = self._meta(db, "clear_ms")
            atoms = {}

            def atom(text):
                if text not in atoms:
                    db.execute("INSERT OR IGNORE INTO atom(v) VALUES(?)", (text,))
                    atoms[text] = db.execute(
                        "SELECT id FROM atom WHERE v=?", (text,)
                    ).fetchone()[0]
                return atoms[text]

            latest = {}
            first = stored = 0
            for row in rows:
                if row[5] < clear_ms:
                    continue  # written for a generation that was cleared
                (id_, root, parent, depth, type_, at_ms, fleet, epoch) = row[:8]
                producer, seat, execution, scope, data = row[8:]
                cursor = db.execute(
                    "INSERT OR IGNORE INTO entry VALUES"
                    "(NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        id_,
                        root,
                        parent,
                        depth,
                        atom(type_),
                        at_ms,
                        now,
                        fleet,
                        epoch,
                        producer,
                        atom(seat),
                        atom(execution),
                        atom(scope),
                        data,
                    ),
                )
                if cursor.rowcount:  # a repeated ID is ignored
                    first = first or cursor.lastrowid
                    stored += 1
                    for value in (type_, seat, execution, scope):
                        latest[atoms[value]] = cursor.lastrowid
            db.executemany(
                "INSERT OR REPLACE INTO last_use VALUES(?,?)", latest.items()
            )
            # A duplicate ID with unrelated fields cannot retain new atoms.
            db.executemany(
                "DELETE FROM atom WHERE id=? AND NOT EXISTS (SELECT 1 FROM last_use WHERE id=atom.id)",
                ((a,) for a in atoms.values() if a not in latest),
            )
            if first and self._unnoted:
                db.executemany(
                    "INSERT INTO gap VALUES(?,?,?,?)",
                    [(first, k, n, now) for k, n in self._unnoted.items()],
                )
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        if first:
            self._unnoted.clear()
        return stored

    def _bound(self, db):
        """Bounded cleanup: one batch for age, up to four batches for size."""
        oldest = db.execute(
            "SELECT saved_ms FROM entry ORDER BY seq LIMIT 1"
        ).fetchone()
        if oldest and oldest[0] < _now() - self.retention_ms:
            self._prune(db, older_than_ms=_now() - self.retention_ms)
        for _ in range(4):
            if os.path.getsize(self.path) <= self.max_bytes:
                break
            self._prune(db, oversize=True)

    # -- maintenance ------------------------------------------------------

    @staticmethod
    def _meta(db, key):
        return db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()[0]

    def _prune(self, db, older_than_ms=None, oversize=False):
        db.execute("BEGIN IMMEDIATE")
        try:
            head = "SELECT seq, saved_ms FROM entry ORDER BY seq LIMIT ?"
            if oversize:
                total = db.execute("SELECT count(*) FROM entry").fetchone()[0]
                limit = min(BATCH * 10, max(1, total // 10))
                cut = db.execute(f"SELECT max(seq) FROM ({head})", (limit,)).fetchone()[
                    0
                ]
            else:
                cut = db.execute(
                    f"SELECT max(seq) FROM ({head}) WHERE saved_ms <= ?",
                    (BATCH, older_than_ms),
                ).fetchone()[0]
            count = 0
            if cut:
                count = db.execute("DELETE FROM entry WHERE seq<=?", (cut,)).rowcount
                db.execute(
                    "DELETE FROM atom WHERE id IN (SELECT id FROM last_use WHERE seq<=?)",
                    (cut,),
                )
                db.execute("DELETE FROM last_use WHERE seq<=?", (cut,))
                db.execute("DELETE FROM gap WHERE before<=?", (cut,))
                db.execute(
                    "INSERT INTO gap VALUES(?, 'pruned', ?, ?)", (cut, count, _now())
                )
                db.execute("UPDATE meta SET v=max(v, ?) WHERE k='floor'", (cut,))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        if count:
            db.execute("PRAGMA incremental_vacuum")
        return count

    def prune(self, older_than_hours=None, max_bytes=None):
        """Delete old or excess rows until within bounds. Returns rows removed."""
        if self.path is None or not os.path.exists(self.path):
            return 0
        cutoff = _now() - int(
            (
                self.retention_ms / 3_600_000
                if older_than_hours is None
                else older_than_hours
            )
            * 3_600_000
        )
        limit = self.max_bytes if max_bytes is None else max_bytes
        removed = 0
        with closing(self._connect(timeout=5)) as db:
            db.execute("DROP TABLE IF EXISTS event")  # pre-0.9 disposable log
            self._compact(db)
            while n := self._prune(db, older_than_ms=cutoff):
                removed += n
            while os.path.getsize(self.path) > limit and (
                n := self._prune(db, oversize=True)
            ):
                removed += n
        return removed

    def clear(self):
        """Remove every row and invalidate every cursor."""
        if self.path is None or not os.path.exists(self.path):
            return
        with closing(self._connect(timeout=5)) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                floor = db.execute(
                    "SELECT coalesce(max(seq), 0) FROM sqlite_sequence"
                    " WHERE name='entry'"
                ).fetchone()[0]
                for sql in (
                    "DROP TABLE IF EXISTS event",
                    "DELETE FROM entry",
                    "DELETE FROM gap",
                    "DELETE FROM atom",
                    "DELETE FROM last_use",
                    "UPDATE meta SET v=lower(hex(randomblob(4))) WHERE k='generation'",
                ):
                    db.execute(sql)
                now = _now()
                db.execute("UPDATE meta SET v=? WHERE k='floor'", (floor,))
                db.execute("UPDATE meta SET v=? WHERE k='clear_ms'", (now,))
                db.execute("INSERT INTO gap VALUES(?, 'cleared', 0, ?)", (floor, now))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
            self._compact(db)

    @staticmethod
    def _compact(db):
        """Return free pages to the file system. Converts older files once."""
        if db.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
            db.execute("PRAGMA auto_vacuum=INCREMENTAL")
            db.execute("VACUUM")
        else:
            db.execute("PRAGMA incremental_vacuum")

    # -- reading ------------------------------------------------------------

    def _reader(self):
        if self.path is None or not os.path.exists(self.path):
            return None
        db = sqlite3.connect(
            Path(self.path).resolve().as_uri() + "?mode=ro",
            uri=True,
            timeout=5,
            isolation_level=None,
        )
        db.execute("BEGIN")  # one snapshot per page
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='entry'").fetchone():
            db.close()
            return None
        return db

    def read(self, after=None, limit=100, fleet=None, epoch=None, producer=None):
        """Page events in append order. Filters scope the returned cursor."""
        limit = max(1, min(int(limit), 1000))
        tag = _scope_tag(fleet, epoch, producer)
        page = {"aos": 1, "events": [], "gaps": [], "cursor": after, "more": False}
        db = self._reader()
        if db is None:
            if after is not None:
                raise StaleCursor("history disappeared")
            return page
        with closing(db):
            generation, floor = (self._meta(db, "generation"), self._meta(db, "floor"))
            start = 0
            high = max(
                floor,
                db.execute("SELECT coalesce(max(seq),0) FROM entry").fetchone()[0],
            )
            if after is not None:
                try:
                    gen, seq, scoped, *end = after.split(".")
                    start = int(seq)
                    if end:
                        if len(end) != 1 or not start < int(end[0]) <= high:
                            raise ValueError
                        high = int(end[0])
                    if not 0 <= start <= high:
                        raise ValueError
                except (AttributeError, ValueError):
                    raise StaleCursor("malformed cursor") from None
                if gen != generation or scoped != tag:
                    raise StaleCursor("cursor is from another generation or scope")
                if start < floor:
                    raise StaleCursor("events after this cursor were pruned")
            where, args = ["e.seq > ?", "e.seq <= ?"], [start, high]
            for column, value, convert in (
                ("fleet", fleet, lambda v: uuid.UUID(v).bytes),
                ("epoch", epoch, int),
                ("producer", producer, lambda v: uuid.UUID(v).bytes),
            ):
                if value is not None:
                    where.append(f"e.{column}=?")
                    args.append(convert(value))
            rows = db.execute(
                f"{READ} WHERE {' AND '.join(where)} ORDER BY e.seq LIMIT ?",
                (*args, limit + 1),
            ).fetchall()
            page["more"] = len(rows) > limit
            rows = rows[:limit]
            last = rows[-1][0] if page["more"] else high
            gaps = db.execute(
                "SELECT before,kind,count,at_ms FROM gap WHERE before>? AND before<=? ORDER BY before",
                (start, last),
            ).fetchall()
            page["events"] = [_wire(r) for r in rows]
            page["gaps"] = [
                {"before": b, "kind": k, "count": n, "at_ms": t} for b, k, n, t in gaps
            ]
            page["cursor"] = f"{generation}.{last}.{tag}" + (
                f".{high}" if page["more"] else ""
            )
        return page

    def trace(self, event_id):
        """Return the retained chain that shares the event's root."""
        found = {"root": None, "events": [], "missing": []}
        key = uuid.UUID(event_id).bytes
        db = self._reader()
        if db is None:
            return found
        with closing(db):
            hit = db.execute("SELECT root FROM entry WHERE id=?", (key,)).fetchone()
            if not hit:
                return found
            rows = db.execute(
                f"{READ} WHERE e.root=? ORDER BY e.depth, e.seq LIMIT 10000",
                hit,
            ).fetchall()
        events = [_wire(r) for r in rows]
        have = {e["id"] for e in events}
        found["root"] = str(uuid.UUID(bytes=hit[0]))
        found["events"] = events
        found["missing"] = sorted(
            {e["parent"] for e in events if e["parent"] and e["parent"] not in have}
        )
        return found

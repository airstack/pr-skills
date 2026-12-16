"""Private watch store: pending reasons, batches, receipts, cursors and health.

Lock order: board lock, fleet lock, watch database. Open the database only under the fleet lock.
No network call or sleep while either lock is held. Fleet state holds the mode, generation and
subscriptions under `watch`. Never initialize over unexplained state.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import aos_seatrec
import aos_state as state

VERSION = 2
PAGE_REASONS = 32
PAGE_BYTES = 4096
GRACE_S = 120
FORWARD_MAX_S = 3600
HEARTBEAT_S = 15
STALE_S = 60
# Reasons a pause never suppresses.
URGENT = ("control", "safety", "reconcile")
OPEN = ("pending", "delivered")
# Reason states: pending, delivered, acked, superseded (a newer revision), retired (the source dropped open work),
# cleared (the source dropped acknowledged work), replaced (a batch revision returned it). Each observation of a
# revision is its own row, so an old token or fence can never touch a later occurrence of the same revision.
CLOSED = ("acked", "superseded", "retired", "cleared")
ID = re.compile(r"[\w-]{1,80}")
TOKEN = re.compile(r"w[0-9a-f]{24}")
# Subjects and revisions longer than this are replaced by a digest so one reason line always fits a page.
FIELD_MAX = 96

SCHEMA = """
CREATE TABLE identity(repository TEXT NOT NULL, fleet TEXT NOT NULL, epoch INTEGER NOT NULL,
 token TEXT NOT NULL, version INTEGER NOT NULL);
CREATE TABLE generation(id INTEGER PRIMARY KEY, seat TEXT NOT NULL, execution TEXT NOT NULL,
 started REAL NOT NULL, fenced REAL, reason TEXT);
CREATE TABLE reason(id INTEGER PRIMARY KEY AUTOINCREMENT, seat TEXT NOT NULL, source TEXT NOT NULL,
 subject TEXT NOT NULL, revision TEXT NOT NULL, code TEXT NOT NULL, class TEXT NOT NULL,
 state TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL);
CREATE INDEX open_reason ON reason(seat, state, id);
CREATE INDEX subject_reason ON reason(seat, source, subject, id);
CREATE TABLE batch(id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE NOT NULL, seat TEXT NOT NULL,
 execution TEXT NOT NULL, subscription INTEGER NOT NULL, created REAL NOT NULL, delivered REAL,
 acked REAL, state TEXT NOT NULL, more INTEGER NOT NULL);
CREATE INDEX open_batch ON batch(seat, state);
CREATE TABLE member(batch INTEGER NOT NULL REFERENCES batch(id), reason INTEGER NOT NULL REFERENCES reason(id),
 PRIMARY KEY(batch, reason));
CREATE TABLE receipt(token TEXT NOT NULL, seat TEXT NOT NULL, execution TEXT NOT NULL, kind TEXT NOT NULL,
 at REAL NOT NULL, PRIMARY KEY(token, seat, execution, kind));
CREATE TABLE forward(batch INTEGER NOT NULL REFERENCES batch(id), seat TEXT NOT NULL, sent REAL NOT NULL,
 attempts INTEGER NOT NULL, next REAL NOT NULL, first REAL NOT NULL, PRIMARY KEY(batch, seat));
CREATE TABLE waiter(seat TEXT NOT NULL, execution TEXT NOT NULL, transport TEXT NOT NULL, since REAL NOT NULL,
 PRIMARY KEY(seat, execution));
CREATE TABLE cursor(source TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE health(source TEXT PRIMARY KEY, ok REAL, failing REAL, failures INTEGER NOT NULL DEFAULT 0,
 next REAL NOT NULL DEFAULT 0, reported INTEGER NOT NULL DEFAULT 0, detail TEXT);
CREATE TABLE evidence(source TEXT NOT NULL, subject TEXT NOT NULL, value TEXT NOT NULL, seen REAL NOT NULL,
 PRIMARY KEY(source, subject));
CREATE TABLE progress(seat TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE stall(seat TEXT PRIMARY KEY, since REAL NOT NULL, level INTEGER NOT NULL, interval REAL NOT NULL,
 next REAL NOT NULL);
CREATE TABLE metric(source TEXT PRIMARY KEY, calls INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0,
 errors INTEGER NOT NULL DEFAULT 0);
CREATE TABLE flag(name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Degraded(Exception):
    """Missing, mismatched or unreadable watch storage. Callers restore the existing waits."""


def digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def checked_id(value: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise state.Refused("invalid seat or execution ID")
    return value


def directory() -> Path:
    return state.path().parent / "watch"


def db_path() -> Path:
    return state.path().with_name("watch.sqlite3")


def section(data) -> dict | None:
    return data.get("watch")


def sync_directory(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def identity(data, token):
    return (data["repository"], data["fleet"], data["epoch"], token, VERSION)


def initialize(data) -> dict:
    """Create the store and the `watch` section. Caller holds a fleet transaction."""
    if section(data) is not None or db_path().exists():
        raise Degraded("unexplained watch state: restore the matching store and fleet state")
    token = state.key("watch")
    path = db_path()
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    try:
        with closing(sqlite3.connect(path, timeout=1)) as db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO identity VALUES(?,?,?,?,?)", identity(data, token))
            db.commit()
    except sqlite3.Error:
        path.unlink(missing_ok=True)
        raise
    sync_directory(path.parent)
    data["watch"] = dict(
        schema=1, token=token, mode="off", generation=0, supervisor=None, subscriptions={}, epochs=0, quiet=None
    )
    return data["watch"]


@contextmanager
def database(data, *, write=True):
    """Caller holds the fleet lock. Raise Degraded on any mismatch, never repair silently."""
    w = section(data)
    path = db_path()
    if w is None:
        if path.exists():
            raise Degraded("orphan watch database")
        raise Degraded("watch not initialized")
    if not path.is_file():
        raise Degraded("missing watch database")
    mode = "rw" if write else "ro"
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + f"?mode={mode}", uri=True, timeout=1)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("SELECT * FROM identity").fetchall() != [identity(data, w["token"])]:
                raise Degraded("watch authority mismatch")
            if w["generation"] and not db.execute("SELECT 1 FROM generation WHERE id=?", (w["generation"],)).fetchone():
                raise Degraded("watch generation mismatch")
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN")
                yield db
    except sqlite3.Error as exc:
        raise Degraded("watch database unavailable or invalid") from exc


@contextmanager
def locked():
    """Fleet lock plus a read of fleet state. Nothing here saves fleet state."""
    file = state.path()
    if not file.is_file():
        raise state.Refused("missing fleet state")
    with aos_seatrec.locked(file):
        yield state.read()


# --- reasons --------------------------------------------------------------


def bounded(text) -> str:
    text = str(text)
    return text if len(text) <= FIELD_MAX and "|" not in text and "\n" not in text else "h:" + digest(text)


def latest(db, seat, source, subject):
    return db.execute(
        "SELECT * FROM reason WHERE seat=? AND source=? AND subject=? ORDER BY id DESC LIMIT 1", (seat, source, subject)
    ).fetchone()


def observe(db, now, seat, source, subject, revision, code, cls="normal", *, supersede=True) -> bool:
    """Record one pending reason. Collapse repeats of the latest revision while it is open or acknowledged.
    Supersede other open revisions of the subject. A revision that returns after a different one, or after its
    source dropped it, gets a new row: an old batch, token or fence never reaches the new occurrence."""
    subject, revision = bounded(subject), bounded(revision)
    if supersede:
        row = latest(db, seat, source, subject)
        if row is not None and row["revision"] == revision and row["state"] in OPEN + ("acked",):
            return False
        retire(db, now, seat, source, subject, "superseded")
    elif db.execute(
        "SELECT 1 FROM reason WHERE seat=? AND source=? AND subject=? AND revision=? AND state IN"
        " ('pending','delivered','acked')",
        (seat, source, subject, revision),
    ).fetchone():
        return False
    db.execute(
        "INSERT INTO reason(seat,source,subject,revision,code,class,state,created,changed) VALUES(?,?,?,?,?,?,?,?,?)",
        (seat, source, subject, revision, bounded(code), cls, "pending", now, now),
    )
    return True


def retire(db, now, seat, source, subject, how="retired", revision=None) -> int:
    """End open reasons for a subject. Delivered batches keep their token. A later ack is harmless."""
    sql = "UPDATE reason SET state=?, changed=? WHERE seat=? AND source=? AND subject=? AND state IN ('pending','delivered')"
    args = [how, now, seat, source, subject]
    if revision is not None:
        sql += " AND revision=?"
        args.append(revision)
    return db.execute(sql, args).rowcount


def open_reasons(db, seat=None, source=None):
    sql = "SELECT * FROM reason WHERE state IN ('pending','delivered')"
    args = []
    if seat is not None:
        sql += " AND seat=?"
        args.append(seat)
    if source is not None:
        sql += " AND source=?"
        args.append(source)
    return db.execute(sql + " ORDER BY id", args).fetchall()


def reconcile_source(db, now, source, desired, *, seats=None) -> None:
    """A complete local snapshot. Add what is new. Retire open reasons that the source no longer holds.
    `desired` holds (seat, subject, revision, code, class) rows. `seats` limits retirement."""
    # One revision per subject: two would supersede each other on every pass.
    want = {}
    for seat, subject, revision, code, cls in desired:
        want[(seat, bounded(subject))] = (bounded(revision), code, cls)
    for (seat, subject), (revision, code, cls) in want.items():
        observe(db, now, seat, source, subject, revision, code, cls)
    for row in db.execute(
        "SELECT * FROM reason WHERE source=? AND state IN ('pending','delivered','acked')", (source,)
    ).fetchall():
        if seats is not None and row["seat"] not in seats:
            continue
        if want.get((row["seat"], row["subject"]), (None,))[0] != row["revision"]:
            # Open work the source dropped retires. Acknowledged work it dropped clears, so a return is new work.
            how = "cleared" if row["state"] == "acked" else "retired"
            db.execute("UPDATE reason SET state=?, changed=? WHERE id=?", (how, now, row["id"]))


# --- cursors, evidence, health -------------------------------------------


def cursor(db, source, default=None):
    row = db.execute("SELECT value FROM cursor WHERE source=?", (source,)).fetchone()
    return json.loads(row[0]) if row else default


def set_cursor(db, now, source, value) -> None:
    db.execute(
        "INSERT INTO cursor VALUES(?,?,?) ON CONFLICT(source) DO UPDATE SET value=excluded.value, updated=excluded.updated",
        (source, json.dumps(value, sort_keys=True), now),
    )


def evidence(db, source):
    return {
        r["subject"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM evidence WHERE source=?", (source,))
    }


def set_evidence(db, now, source, subject, value) -> None:
    db.execute(
        "INSERT INTO evidence VALUES(?,?,?,?) ON CONFLICT(source,subject) DO UPDATE SET value=excluded.value, seen=excluded.seen",
        (source, subject, json.dumps(value, sort_keys=True), now),
    )


def health(db, source):
    row = db.execute("SELECT * FROM health WHERE source=?", (source,)).fetchone()
    return dict(row) if row else dict(source=source, ok=None, failing=None, failures=0, next=0, reported=0, detail=None)


def record_ok(db, now, source) -> bool:
    """Return True when this ends an outage."""
    h = health(db, source)
    db.execute(
        "INSERT INTO health(source,ok,failing,failures,next,reported,detail) VALUES(?,?,NULL,0,0,0,NULL)"
        " ON CONFLICT(source) DO UPDATE SET ok=excluded.ok, failing=NULL, failures=0, next=0, reported=0, detail=NULL",
        (source, now),
    )
    return h["failing"] is not None


def backoff(failures: int, retry_after: float | None = None) -> float:
    """Exponential from 5 to 300 seconds. Honor a longer retry-after."""
    delay = min(300.0, 5.0 * 2 ** min(6, max(0, failures - 1)))
    return max(delay, float(retry_after or 0))


def record_failure(db, now, source, detail, retry_after=None) -> bool:
    """Return True only for the first failure of an outage. Keep the last good evidence."""
    h = health(db, source)
    failures = h["failures"] + 1
    first = h["failing"] is None
    db.execute(
        "INSERT INTO health(source,ok,failing,failures,next,reported,detail) VALUES(?,?,?,?,?,?,?)"
        " ON CONFLICT(source) DO UPDATE SET failing=excluded.failing, failures=excluded.failures,"
        " next=excluded.next, reported=excluded.reported, detail=excluded.detail",
        (source, h["ok"], h["failing"] or now, failures, now + backoff(failures, retry_after), 1, detail[:200]),
    )
    return first


def count(db, source, calls=0, size=0, errors=0) -> None:
    db.execute(
        "INSERT INTO metric VALUES(?,?,?,?) ON CONFLICT(source) DO UPDATE SET calls=calls+excluded.calls,"
        " bytes=bytes+excluded.bytes, errors=errors+excluded.errors",
        (source, calls, size, errors),
    )


def flag(db, name, default=None):
    row = db.execute("SELECT value FROM flag WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else default


def set_flag(db, name, value) -> None:
    db.execute(
        "INSERT INTO flag VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        (name, json.dumps(value, sort_keys=True)),
    )


# --- generations ----------------------------------------------------------


def begin_generation(data, db, now, seat, execution) -> int:
    """Fence every earlier generation, then record a new one. Caller saves fleet state after commit."""
    w = data["watch"]
    db.execute("UPDATE generation SET fenced=?, reason='replaced' WHERE fenced IS NULL", (now,))
    top = db.execute("SELECT COALESCE(MAX(id),0) FROM generation").fetchone()[0]
    number = max(top, w["generation"]) + 1
    db.execute("INSERT INTO generation(id,seat,execution,started) VALUES(?,?,?,?)", (number, seat, execution, now))
    return number


def fence_generation(db, now, number, reason) -> None:
    db.execute("UPDATE generation SET fenced=?, reason=? WHERE id=? AND fenced IS NULL", (now, reason, number))


def generation_live(data, db, number) -> bool:
    w = section(data) or {}
    if w.get("generation") != number or w.get("mode") != "shadow":
        return False
    row = db.execute("SELECT fenced FROM generation WHERE id=?", (number,)).fetchone()
    return bool(row) and row[0] is None


# --- heartbeat ------------------------------------------------------------


def heartbeat_path() -> Path:
    return directory() / "heartbeat.json"


def write_heartbeat(generation, instance, now) -> None:
    directory().mkdir(exist_ok=True)
    state.write_atomic(
        heartbeat_path(), json.dumps(dict(generation=generation, instance=instance, at=now, pid=os.getpid()))
    )


def read_heartbeat() -> dict:
    try:
        value = json.loads(heartbeat_path().read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def heartbeat_age(data, now) -> float | None:
    """Seconds since the current generation's heartbeat. None when there is none."""
    w = section(data) or {}
    beat = read_heartbeat()
    if not w.get("generation") or beat.get("generation") != w["generation"]:
        return None
    try:
        return max(0.0, now - float(beat["at"]))
    except (KeyError, TypeError, ValueError):
        return None


def collector_fresh(data, now) -> bool:
    age = heartbeat_age(data, now)
    return (section(data) or {}).get("mode") == "shadow" and age is not None and age <= STALE_S


# --- process locks --------------------------------------------------------


def try_lock(path: Path):
    """A nonblocking lock held until the returned descriptor closes. None when another holder exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if aos_seatrec.acquire(fd, 0):
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def held(path: Path) -> bool:
    """True only when another holder verifiably holds the lock now."""
    if not path.exists():
        return False
    fd = try_lock(path)
    if fd is None:
        return True
    os.close(fd)
    return False


def collector_lock() -> Path:
    return directory() / "collector.lock"


def waiter_lock(execution) -> Path:
    return directory() / "wait" / f"{checked_id(execution)}.lock"


def verified_waiter(data, db, seat, execution) -> str | None:
    """How a live wait covers this execution now, else None.

    'self': the execution holds its own wait. 'forward': it holds a forward-only wait for its children and
    covers none of its own work. 'parent': it registered its parent as transport and the parent's current
    execution holds a wait. A registration alone never counts."""
    if not execution:
        return None
    row = db.execute("SELECT transport FROM waiter WHERE seat=? AND execution=?", (seat, execution)).fetchone()
    transport = row[0] if row else "self"
    if transport == "parent":
        parent = data["seats"].get((data["seats"].get(seat) or {}).get("parent") or "")
        run = parent and active_run(parent)
        return "parent" if run and held(waiter_lock(run["id"])) else None
    if not held(waiter_lock(execution)):
        return None
    return "forward" if transport == "forward" else "self"


def active_run(seat):
    runs = seat.get("executions") or []
    return runs[-1] if runs and not runs[-1].get("ended") else None


# --- subscriptions and tokens ---------------------------------------------


def subscription(data, seat_id, execution=None) -> dict | None:
    sub = ((section(data) or {}).get("subscriptions") or {}).get(seat_id)
    if not sub or (execution is not None and sub["execution"] != execution):
        return None
    return sub


def new_token() -> str:
    return "w" + secrets.token_hex(12)


def close_batch(db, now, bid, why) -> None:
    """End one open batch. Its delivered reasons return to pending. Its token can no longer be acknowledged."""
    db.execute("UPDATE batch SET state=? WHERE id=? AND state='open'", (why, bid))
    db.execute(
        "UPDATE reason SET state='pending', changed=? WHERE state='delivered' AND id IN"
        " (SELECT reason FROM member WHERE batch=?)",
        (now, bid),
    )
    db.execute("DELETE FROM forward WHERE batch=?", (bid,))


def fence_seat(data, db, now, seat_id, execution=None, why="fenced") -> int:
    """Fence open batches of one seat. Their reasons return to pending. Pending reasons survive."""
    sql = "SELECT id FROM batch WHERE seat=? AND state='open'"
    args = [seat_id]
    if execution is not None:
        sql += " AND execution=?"
        args.append(execution)
    ids = [r[0] for r in db.execute(sql, args)]
    for bid in ids:
        close_batch(db, now, bid, why)
    if execution is not None:
        db.execute("DELETE FROM waiter WHERE seat=? AND execution=?", (seat_id, execution))
    else:
        db.execute("DELETE FROM waiter WHERE seat=?", (seat_id,))
    return len(ids)

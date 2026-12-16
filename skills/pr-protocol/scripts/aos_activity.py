"""Operational activity storage (#104). Always enter with the fleet lock. Never touch the shadow outbox."""

from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import sys
import time

import aos_state as state
from aos_mail_store import sync_directory

SCHEMA = """
CREATE TABLE meta(schema INTEGER, repository TEXT, fleet TEXT, epoch INTEGER, generation TEXT,
 floor INTEGER DEFAULT 0, high INTEGER DEFAULT 0, gaps INTEGER DEFAULT 0, lastGap REAL);
CREATE TABLE events(seq INTEGER PRIMARY KEY, at REAL, id TEXT UNIQUE, kind TEXT, seat TEXT,
 execution TEXT, skill TEXT, lane TEXT, pr INTEGER, issue INTEGER, board INTEGER, body TEXT NOT NULL);
CREATE INDEX by_time ON events(at);
CREATE INDEX by_seat ON events(seat,seq);
CREATE INDEX by_lane ON events(lane,seq);
CREATE INDEX by_kind ON events(kind,seq);
CREATE INDEX by_pr ON events(pr,seq);
CREATE INDEX by_issue ON events(issue,seq);
CREATE TABLE management(action TEXT PRIMARY KEY, lastAt REAL, total INTEGER);
CREATE TABLE seen(id TEXT PRIMARY KEY, digest TEXT NOT NULL, seq INTEGER UNIQUE);
CREATE TABLE readers(seat TEXT, scope TEXT, cursor INTEGER, acknowledged REAL,
 mark TEXT, execution TEXT, through INTEGER, PRIMARY KEY(seat,scope));
"""
COLUMNS = "at id kind seat execution skill lane pr issue board".split()
ACTIONS = set(
    (
        "assign review-claim review-release round-start verdict finding finding-ack hold hold-clear "
        "signoff reopen split-request issue-claim director-claim register directive lane-report "
        "design-done stand-down"
    ).split()
)
REASONS = {"stale", "grace", "untaken", "dead-land", "main-red", "paused", "unknown"}
STATES = ("working", "waiting", "blocked", "done")
KINDS = {
    "decision",
    "started",
    "ended",
    "tag",
    "landing",
    "progress",
    "turn-acquired",
    "turn-released",
    "turn-invalidated",
}
TOKEN = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"


def path():
    return state.path().with_name("activity.sqlite")


def enabled(data):
    return isinstance(data.get("activity"), dict) and data["activity"].get("enabled") is True


def metadata(db):
    rows = db.execute("SELECT * FROM meta").fetchall()
    if len(rows) != 1:
        raise ValueError("activity header")
    m = dict(rows[0])
    if (
        m["schema"] != 1
        or not all(type(m[k]) is int and m[k] >= 0 for k in ("floor", "high", "gaps"))
        or m["floor"] > m["high"]
    ):
        raise ValueError("activity schema")
    return m


def private(file):
    st = file.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("unsafe activity file")


@contextmanager
def database(data, *, create=False, write=True):
    file = path()
    if type(data["activity"]["enabled"]) is not bool:
        raise ValueError("invalid capture mode")
    generation = data["activity"]["generation"]
    identity = (1, data["repository"], data["fleet"], data["epoch"], generation)
    if not re.fullmatch("log-[0-9a-f]{24}", generation):
        raise ValueError("invalid generation")
    for suffix in ("-journal", "-wal", "-shm"):
        side = file.with_name(file.name + suffix)
        if os.path.lexists(side):
            private(side)
            if create or suffix != "-journal":
                raise ValueError("unexpected activity sidecar")
    if create:
        os.close(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    private(file)
    with closing(sqlite3.connect(file.absolute().as_uri() + "?mode=rw", uri=True, timeout=0.4)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise ValueError("activity journal mode")
        db.execute("PRAGMA synchronous=FULL")
        with db:
            if create:
                db.executescript("BEGIN IMMEDIATE;" + SCHEMA)
                db.execute("INSERT INTO meta(schema,repository,fleet,epoch,generation) VALUES(?,?,?,?,?)", identity)
            else:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            m = metadata(db)
            if tuple(m[k] for k in ("schema", "repository", "fleet", "epoch", "generation")) != identity:
                raise ValueError("activity identity mismatch")
            bounds = db.execute("SELECT (SELECT min(seq) FROM events),(SELECT max(seq) FROM events)").fetchone()
            expected = (m["floor"] + 1, m["high"]) if m["floor"] < m["high"] else (None, None)
            if tuple(bounds) != expected:
                raise ValueError("invalid activity bounds")
            yield db
    if create:
        sync_directory(file.parent)


def token(value):
    return isinstance(value, str) and bool(re.fullmatch(TOKEN, value))


def number(value):
    return type(value) is int and 0 < value < 2**63


def validate(event):
    if not all(token(event.get(k)) for k in ("seat", "execution", "skill")):
        raise ValueError("invalid actor")
    kind = event["kind"]
    if kind not in KINDS or event["source"] != source(kind) or event["schema"] != 1:
        raise ValueError("invalid event")
    required = {
        "decision": {"decision", "transition", "authority", "revision"},
        "started": {"time"},
        "ended": {"time"},
        "progress": {"status"},
        "tag": {"action", "comment"},
        "landing": {"pr", "sha", "head"},
        "turn-invalidated": {"turn", "reason"},
    }
    if not (required.get(kind, {"turn"}) | {"at", "id", "lane"}) <= event.keys():
        raise ValueError("missing activity field")
    if kind == "decision":
        if ("pr" in event) == ("issue" in event) or ("head" in event) != ("pr" in event):
            raise ValueError("invalid decision scope")
    for k, v in event.items():
        if kind == "decision":
            if k == "decision" and re.fullmatch("[0-9a-f]{64}", v):
                continue
            if k == "revision" and number(v):
                continue
            if k == "authority" and v in ("advice", "ruling"):
                continue
            if k == "transition" and v in ("pending", "answered", "abstained", "escalated", "closed", "superseded"):
                continue
        if k in ("seat", "execution", "skill", "schema", "kind", "source"):
            continue
        if k == "at" and type(v) in (float, int) and math.isfinite(v) and v > 0:
            continue
        if k == "id" and re.fullmatch("[0-9a-f]{64}", v):
            continue
        if k in ("lane", "target_lane", "turn_lane", "holder", "turn") and (v is None or token(v)):
            continue
        if k in ("pr", "issue", "board", "comment") and number(v):
            continue
        if k == "prs" and isinstance(v, list) and all(number(n) for n in v):
            continue
        if k in ("head", "sha") and re.fullmatch("[0-9a-f]{40}", v):
            continue
        if k == "time" and datetime.fromisoformat(v.replace("Z", "+00:00")).tzinfo:
            continue
        if (k == "action" and v in ACTIONS) or (k == "reason" and v in REASONS) or (k == "status" and v in STATES):
            continue
        raise ValueError("invalid activity field")


def source(kind):
    return {
        "decision": "fleet",
        "started": "fleet",
        "ended": "fleet",
        "tag": "github",
        "landing": "github",
        "progress": "seat",
    }.get(kind, "board")


def decode(row):
    raw = row["body"]
    if len(raw.encode()) > 4096:
        raise ValueError("oversized activity")
    event = json.loads(raw)
    validate(event)
    if any(event.get(k) != row[k] for k in COLUMNS):
        raise ValueError("inconsistent event")
    return dict(event, seq=row["seq"])


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def append(db, seat, execution, kind, key, **fields):
    """One stable source key per fact. Only the digest of an idempotency key leaves the caller."""
    m = metadata(db)
    ident = digest([m["generation"], kind, key])
    event = dict(
        schema=1,
        id=ident,
        kind=kind,
        source=source(kind),
        seat=seat["id"],
        execution=execution["id"],
        lane=seat.get("lane"),
        skill=seat["skill"],
        **{k: v for k, v in fields.items() if v is not None},
    )
    fingerprint = digest(event)
    old = db.execute("SELECT digest,seq FROM seen WHERE id=?", (ident,)).fetchone()
    if old:
        if old["digest"] != fingerprint:
            raise state.Refused("activity key reused with different content")
        return old["seq"]
    event["at"] = time.time()
    validate(event)
    raw = json.dumps(event, sort_keys=True, separators=(",", ":"))
    if len(raw.encode()) > 4096:
        raise ValueError("oversized event")
    seq = m["high"] + 1
    db.execute("INSERT INTO seen VALUES(?,?,?)", (ident, fingerprint, seq))
    db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (seq, *(event.get(k) for k in COLUMNS), raw))
    db.execute("UPDATE meta SET high=?", (seq,))
    return seq


def gap(db):
    db.execute("UPDATE meta SET gaps=gaps+1,lastGap=?", (time.time(),))


def missed(data):
    """A failed observation must never change the result of a completed operation."""
    print("ACTIVITY|gap|verify source before relying on history", file=sys.stderr)
    try:
        if enabled(data):
            with database(data) as db:
                gap(db)
    except Exception:
        # Leave durable evidence even when SQLite itself is busy. Never follow a marker link.
        try:
            state.write_atomic(path().with_suffix(".gap"), state.now())
        except Exception:
            pass


def record(data, seat, execution, kind, key, **fields):
    try:
        if enabled(data):
            with database(data) as db:
                append(db, seat, execution, kind, key, **fields)
        return True
    except Exception:
        missed(data)
        return False

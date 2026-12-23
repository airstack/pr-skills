import json
import sqlite3
import time
from contextlib import closing

from aos.core.location import database, mounts, sqlite_uri


def open_history(root):
    path = root / "events/events.sqlite"
    database(path, mounts())
    return closing(sqlite3.connect(sqlite_uri(path) + "?mode=ro", uri=True, timeout=0))


def page(root, cursor=None, limit=100, **filters):
    if cursor is not None and (
        not isinstance(cursor, (list, tuple))
        or len(cursor) != 2
        or not isinstance(cursor[0], str)
        or type(cursor[1]) != int
        or cursor[1] < 0
        or cursor[1] >= 2**63
    ):
        raise ValueError("Invalid history cursor")
    if not 1 <= limit <= 256 or set(filters) - {
        "seat",
        "topic",
        "call",
        "type",
        "since",
        "until",
    }:
        raise ValueError("Invalid history query")
    with open_history(root) as db:
        store, floor = db.execute("SELECT id,floor FROM store").fetchone()
        if cursor and (cursor[0] != store or cursor[1] < floor):
            raise ValueError("Replaced store or retention overrun")
        where = ["seq>?"]
        values = [cursor[1] if cursor else floor]
        for key, value in filters.items():
            where.append(
                {"since": "recorded>=?", "until": "recorded<=?"}.get(key, key + "=?")
            )
            values.append(value)
        rows = db.execute(
            "SELECT payload FROM events WHERE "
            + " AND ".join(where)
            + " ORDER BY seq LIMIT ?",
            (*values, limit),
        )
        events = [json.loads(row[0]) for row in rows]
        return dict(
            events=events, cursor=(store, events[-1]["seq"] if events else values[0])
        )


def status(store, high=None, *, opener=open_history):
    """Report every gap and loss. `recent` says whether one is less than a day old.

    A trailing gap can still be in flight, so it does not count as recent.
    """
    since = time.time() - 86400
    if high is None:
        (high,) = store.db.execute("SELECT seq FROM project").fetchone()
    report = dict(
        log_gap=(store.root / "logs/gap").exists(),
        high=high,
        losses={},
        gaps=[],
        retained=None,
        recent=False,
    )
    try:
        lines = (store.root / "events/losses").read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            count, reason, *at = line.split()
            count, at = int(count), float(at[0]) if at else None
        except ValueError:
            continue
        # Old versions wrote no time.
        report["recent"] |= at is None or at > since
        report["losses"][reason] = report["losses"].get(reason, 0) + count
    last = 0
    try:
        with opener(store.root) as db:
            (last,) = db.execute("SELECT floor FROM store").fetchone()
            report["floor"] = last
            report["maintenance_failures"] = db.execute(
                "SELECT count(*) FROM events WHERE type='maintenance.failed' AND seq<=?",
                (high,),
            ).fetchone()[0]
            report["retained"] = tuple(
                db.execute("SELECT min(seq),max(seq) FROM events").fetchone()
            )
            for seq, recorded in db.execute(
                "SELECT seq,recorded FROM events WHERE seq<=? ORDER BY seq", (high,)
            ):
                if seq > last + 1:
                    report["gaps"].append((last + 1, seq - 1))
                    report["recent"] |= not recorded or recorded > since
                last = seq
    except (ValueError, sqlite3.Error, OSError):
        report["unavailable"] = True
    if last < high:
        report["gaps"].append((last + 1, high))
    return report

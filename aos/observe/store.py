"""Direct best-effort inserts. The disposable writer owns all history I/O."""

import fcntl
import json
import os
lazy import shutil
lazy import socket
import sqlite3
lazy import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from aos import release_fds
from aos.core.location import RESERVE, check, database, mounts
from aos.core import uid

CAP = 512 << 20
SCHEMA = """
CREATE TABLE IF NOT EXISTS store(id TEXT PRIMARY KEY, floor INTEGER, pruned_arrival INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(
 arrival INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, id TEXT, seq INTEGER, seat TEXT, topic TEXT, call TEXT,
 type TEXT, recorded REAL, payload TEXT, UNIQUE(project,id));
CREATE UNIQUE INDEX IF NOT EXISTS ordering ON events(project,seq);
"""


def loss(folder, n, reason):
    if not n:
        return
    try:
        with (folder / "losses").open("ab", buffering=0) as log:
            if log.tell() < 1 << 20:
                log.write(f"{n} {reason} {time.time()}\n".encode())
    except OSError:
        pass


def footprint(path):
    total = 0
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            total += os.stat(str(path) + suffix).st_size
        except FileNotFoundError:
            pass
    return total


def allocation(folder):
    return os.fdopen(
        os.open(folder / "allocation", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600),
        "ab",
    )


# The detached consumer can wait for the lock. No command waits for it.
WAIT_SECONDS = 2


def record(root, events, cap=CAP, wait=0.010):
    folder = root / "events"
    path = folder / "events.sqlite"
    end = time.monotonic() + wait
    try:
        table = mounts()
        check(folder, table, directory=True)
        check(folder / "allocation", table)
        rows = [
            (
                e["project"],
                e["id"],
                e["seq"],
                e["seat_id"],
                e["topic"],
                e["call"],
                e["type"],
                e["recorded_at"],
                json.dumps(e, sort_keys=True),
            )
            for e in events
        ]
        # One reservation covers DB, WAL, shared memory, temporary and batch growth.
        with allocation(folder) as guard:
            while True:
                try:
                    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        loss(folder, len(events), "lock_busy")
                        return
                    time.sleep(0.002)
            # SQLite creates and unlinks sidecars on open and last close.
            # Inspect them only while other history writers are excluded.
            database(path, table)
            growth = (256 << 10) + sum(65536 + 4 * len(r[-1]) for r in rows)
            if (
                (root / "state/reserve").stat().st_blocks * 512 < RESERVE
                or footprint(path) + growth > cap
                or shutil.disk_usage(folder).free < growth + (16 << 20)
            ):
                loss(folder, len(rows), "quota")
                return
            with closing(
                sqlite3.connect(path, timeout=max(0.002, end - time.monotonic()), isolation_level=None)
            ) as db:
                os.chmod(path, 0o600)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=OFF")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version in (0, 1):
                    # One transaction, so a reader never sees tables without the store row.
                    db.executescript(
                        "BEGIN IMMEDIATE;"
                        + ("DROP TABLE events;DROP TABLE store;" if version == 1 else "")
                        + SCHEMA
                        + f"INSERT INTO store(id,floor) VALUES('{uid()}',0);"
                        + "".join(
                            f"CREATE INDEX by_{key} ON events({key},seq);"
                            for key in ("seat", "topic", "call", "type", "recorded")
                        )
                        + "PRAGMA user_version=2;COMMIT;"
                    )
                db.execute(
                    f"PRAGMA busy_timeout={max(0, int((end - time.monotonic()) * 1000))}"
                )
                db.execute("BEGIN IMMEDIATE")
                for row in rows:
                    if not db.execute(
                        "INSERT OR IGNORE INTO events VALUES(NULL,?,?,?,?,?,?,?,?,?)", row
                    ).rowcount:
                        existing = db.execute(
                            "SELECT payload FROM events WHERE project=? AND id=?",
                            row[:2],
                        ).fetchone()
                        if not existing or existing[0] != row[-1]:
                            raise sqlite3.IntegrityError("conflicting payload")
                db.commit()
    except (sqlite3.Error, OSError, ValueError) as err:
        loss(folder, len(events), type(err).__name__)


class Writer:
    observe = None

    def __init__(self, root, cap=CAP):
        self.root, self.cap = root, cap
        self.channel = None
        self.dropped = self.log_dropped = 0

    def offer(self, events):
        for i in range(0, len(events), 256):
            self.send(events[i : i + 256])
        if self.observe:
            self.observe(events)

    def send(self, batch):
        if self.channel is None:
            parent, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
            with child:
                self.worker = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "aos.observe.store",
                        str(self.root),
                        str(self.cap),
                    ],
                    stdin=child,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    pass_fds=release_fds(),
                    cwd=Path(__file__).resolve().parents[2],
                )
            parent.setblocking(False)
            self.channel = parent
        try:
            self.channel.send(json.dumps([self.dropped, self.log_dropped, batch]).encode())
            self.dropped = self.log_dropped = 0
        except OSError:
            if isinstance(batch, dict):
                self.log_dropped += len(batch["rows"]) + batch["dropped"]
            else:
                self.dropped += len(batch)

    def close(self):
        if self.channel:
            self.channel.close()
            self.channel = None


def consume():
    os.umask(0o077)
    root, cap = Path(sys.argv[1]), int(sys.argv[2])
    with socket.socket(fileno=0) as channel:
        while packet := channel.recv(1 << 20):
            dropped, log_dropped, batch = json.loads(packet)
            if log_dropped:
                loss(root / "events", log_dropped, "log_overflow")
            if dropped:
                loss(root / "events", dropped, "overflow")
            if isinstance(batch, dict):
                from aos.observe.log import append
                append(root, batch)
            else:
                record(root, batch, cap, WAIT_SECONDS)


def prune(root, settings, now):
    """Disposable history and log segments never prevent state maintenance."""
    path = root / "events/events.sqlite"
    try:
        database(path, mounts())
        if path.exists():
            with (
                allocation(path.parent) as guard,
                closing(sqlite3.connect(path, timeout=0)) as db,
            ):
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                vacuum = footprint(path) + (320 << 10) > settings["history_bytes"]
                page_size = db.execute("PRAGMA page_size").fetchone()[0]
                for _ in range(16):
                    pages = db.execute("PRAGMA page_count").fetchone()[0]
                    free = db.execute("PRAGMA freelist_count").fetchone()[0]
                    over = (pages - free) * page_size + (320 << 10) > settings[
                        "history_bytes"
                    ]
                    rows = db.execute(
                        "SELECT seq,recorded FROM events ORDER BY seq LIMIT 256"
                    ).fetchall()
                    floor = None
                    for seq, recorded in rows:
                        if not over and recorded > now - settings["event_days"] * 86400:
                            break
                        floor = seq
                    if floor is None:
                        break
                    with db:
                        db.execute(
                            """UPDATE store SET floor=max(floor,?), pruned_arrival=max(
                               pruned_arrival,(SELECT max(arrival) FROM events WHERE seq<=?))""",
                            (floor, floor),
                        )
                        db.execute("DELETE FROM events WHERE seq<=?", (floor,))
                if vacuum:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    db.execute("VACUUM")
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except (sqlite3.Error, OSError, ValueError):
        pass
    prune_logs(root, settings, now)
    from aos.observe.settings import prune as prune_definitions
    prune_definitions(root, settings["event_days"], now)


def prune_logs(root, settings, now):
    try:
        logs = root / "logs"
        used = 0
        for file in sorted(
            logs.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True
        ):
            info = file.stat()
            used += info.st_size
            if (
                info.st_mtime <= now - settings["log_days"] * 86400
                or used > settings["log_bytes"]
            ):
                (logs / "gap").touch(mode=0o600)
                file.unlink()
    except OSError:
        pass


if __name__ == "__main__":
    consume()

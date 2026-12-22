"""A lease expiry fences a worker. Only stronger evidence proves death."""

import os
import time
from dataclasses import dataclass
from pathlib import Path

from .store import Failure

BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def start_ticks(path):
    return (path / "stat").read_text().rsplit(")", 1)[1].split()[19]


def identity(pid=None):
    pid = pid or os.getpid()
    path = Path("/proc") / str(pid)
    ticks = start_ticks(path)
    namespace = os.readlink(path / "ns/pid")
    return f"{BOOT}/{namespace}/{pid}/{ticks}"


def gone(sender):
    boot, namespace, pid, ticks = sender.split("/")
    if boot != BOOT:
        return True
    try:
        if os.readlink("/proc/self/ns/pid") != namespace:
            return False
        path = Path("/proc") / str(int(pid))
        try:
            # A reused PID may belong to a user whose namespace is private.
            return start_ticks(path) != ticks or os.readlink(path / "ns/pid") != namespace
        except FileNotFoundError:
            # An inaccessible namespace alone is inconclusive.
            return not path.exists()
    except OSError:
        return False


@dataclass(frozen=True)
class Lease:
    kind: str
    key: str
    holder: str
    generation: int
    until: float = 0

    def check(self, db):
        if not db.execute(
            """SELECT 1 FROM leases WHERE kind=? AND key=? AND holder=?
                          AND generation=? AND boot=? AND until>?""",
            (self.kind, self.key, self.holder, self.generation, BOOT, time.monotonic()),
        ).fetchone():
            raise Failure("FENCED")

    def renew(self, db, duration):
        self.check(db)
        db.execute(
            "UPDATE leases SET until=? WHERE kind=? AND key=?",
            (time.monotonic() + duration, self.kind, self.key),
        )


def acquire(tx, kind, key, holder, duration, dead=None):
    row = tx.db.execute(
        """INSERT INTO leases VALUES(?,?,?,?,?,1)
        ON CONFLICT(kind,key) DO UPDATE SET holder=excluded.holder,boot=excluded.boot,
        until=excluded.until,generation=generation+1
        WHERE boot!=excluded.boot OR until<=? OR holder=? RETURNING generation,until""",
        (kind, key, holder, BOOT, time.monotonic() + duration, time.monotonic(), dead),
    ).fetchone()
    if row:
        return Lease(kind, key, holder, *row)

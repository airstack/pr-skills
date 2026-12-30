"""A lease expiry fences a worker. Only stronger evidence proves death."""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from aos import VERSION
from .store import Failure
lazy from . import machines

BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


SERIES = ".".join((VERSION or "0.10.0").split(".")[:2])


class Here(str):
    """The ID of this machine. It also knows where the records of the other machines are."""

    def __new__(cls, value, home, project=None):
        self = super().__new__(cls, value)
        self.project = project
        self.directory = home / "serve" / SERIES
        self.caller = str(value)  # The machine of the agent that reads the output.
        self.records, self.down, self.until = {}, None, 0
        return self


def serving(here):
    """The only cost of other machines on a hub that has none. The first machine record creates the directory."""
    return isinstance(here, Here) and os.path.isdir(here.directory / "machines")


def machine_of(instance):
    try:
        return json.loads(instance)[0]
    except (ValueError, IndexError, KeyError, TypeError):
        return None


def away(row, here, *, sample=True):
    """The outage of a seat's machine, or None. Nothing may judge, wake or retire the seat during it.

    A thread sample from before the machine returned counts as an outage too. Pass `sample=False`
    only where the caller replaces the sample or has a newer one.
    """
    instance = row["instance"]
    # A string test keeps the seats of this machine free of file access.
    if not instance or instance.startswith(f'["{here}"') or not serving(here):
        return None
    machine = machine_of(instance)
    if machine and machine != here:
        return machines.outage(here, machine, row["refreshed_at"] if sample else None)


def seat_away(db, seat, here, *, sample=True):
    if serving(here):
        row = db.execute("SELECT instance,refreshed_at FROM presence WHERE id=?", (seat,)).fetchone()
        return away(row, here, sample=sample) if row else None


def t3(provider):
    """T3 on this machine, or `t3@<machine>`."""
    return provider == "t3" or remote(provider)


def remote(provider):
    return provider is not None and provider.startswith("t3@")


def t3_sql(column):
    return f"({column}='t3' OR {column} GLOB 't3@*')"


def hint(row, here, text):
    """How the caller reaches a thread. A T3 call works only on the thread's own machine."""
    caller = getattr(here, "caller", here)
    if text and (remote(row["provider"]) or caller != here) and machine_of(row["instance"]) != caller:
        return f"aos inbox send {row['alias']}"
    return text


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

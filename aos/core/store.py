"""One connection per caller. No snapshot crosses a command boundary."""

import errno
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
lazy import random

from . import Failure, location, uid

APP_ID = 1095717642
SCHEMA = 13
now = time.monotonic
cpu = time.thread_time

# A loaded machine pauses a process for longer than a transaction needs. Limit the work by
# processor time. The elapsed limit only stops a paused writer from holding the lock for long.
WORK_SECONDS = 0.010
HOLD_SECONDS = 0.250
WAIT_SECONDS = 3.0
TRIES = 5
SAVED = "An earlier step of this command was saved. Check its result before you run the command again"


def over_budget(used, elapsed):
    if used >= WORK_SECONDS:
        limit = f"it needed more than {WORK_SECONDS * 1000:.0f} ms of processor time"
    elif elapsed >= HOLD_SECONDS:
        limit = f"the machine paused it for more than {HOLD_SECONDS * 1000:.0f} ms"
    else:
        limit = "the time for this command ended"
    return Failure(
        "BUDGET",
        message=f"The write stopped because {limit}",
        next="The database did not change. Run the command again",
        elapsed=elapsed,
        cpu=used,
    )


# SQLite reuses a fully checkpointed log but never makes the file smaller.
WAL_BYTES = 16 << 20
# On a busy project another process is active at almost every moment. One attempt would nearly always fail.
SHRINK_TRIES = 6
SHRINK_PAUSE = 0.3
# Writers wait during an attempt, so this stays far below WAIT_SECONDS.
SHRINK_HOLD = 0.5
SHRINK_FRAMES = 1000


def database_identity(db, project):
    if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        raise ValueError("Unknown state format")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA:
        raise ValueError(
            f"State schema {version}. This runtime needs {SCHEMA}. "
            "Use fresh state (migrations/v0.10.0/README.md, step 9)."
        )
    row = db.execute("SELECT project_id,database_uuid,epoch FROM project").fetchone()
    if not row or row[0] != project:
        raise ValueError("Project mismatch")
    return tuple(row)


def create(root, project):
    location.provision(root)
    path = root / "state/state.sqlite"
    location.database(path, location.mounts())
    os.close(os.open(path, os.O_CREAT | os.O_EXCL, 0o600))
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
        db.execute(
            "INSERT INTO project(singleton,project_id,database_uuid) VALUES(1,?,?)",
            (project, uid()),
        )
        db.commit()
        return database_identity(db, project)


class Tx:
    def __init__(self, db, project, call, actor, operator):
        self.db, self.project, self.call = db, project, call
        self.actor, self.operator = actor, operator
        self.execution = None
        self.token = None
        self.events = []
        self.recipients = 0
        self.wake_targets = set()
        # Recipients whose sender gets an outcome, with the reason if the item should not wake it.
        self.told = {}
        self.sequence, self.number = db.execute(
            "SELECT seq,next_number FROM project"
        ).fetchone()
        self.initial_number = self.number

    def allocate_number(self):
        number = self.number
        self.number += 1
        return number

    def flush(self):
        if self.events or self.initial_number != self.number:
            self.db.execute(
                "UPDATE project SET seq=?,next_number=?", (self.sequence, self.number)
            )

    def event(
        self,
        kind,
        subject,
        rev=1,
        *,
        cause=None,
        topic=None,
        seat=None,
        event_id=None,
        **data,
    ):
        self.sequence += 1
        event = dict(
            seq=self.sequence,
            id=event_id or uid(),
            type=kind,
            v=1,
            project=self.project,
            subject=subject,
            rev=rev,
            call=self.call,
            cause=cause,
            topic=topic,
            seat_id=seat or self.actor,
            actor=self.actor,
            execution=self.token.execution if self.token else self.execution,
            operator=self.operator,
            recorded_at=time.time(),
            data=data,
        )
        self.events.append(event)
        return event


class Store:
    def __init__(self, root, project, history=None, timing=None):
        self.root, self.project = root, project
        self.invocation = None
        self.history, self.timing = history, timing
        self.routing = None
        self._machine_id = None
        self.wake_targets = set()
        self.told = {}
        self.wake_deadline = None
        self.remaining_wait = None
        self.saved = False
        self.path = root / "state/state.sqlite"
        location.database(self.path, location.mounts())
        uri = location.sqlite_uri(self.path)
        with closing(
            sqlite3.connect(uri + "?mode=ro", uri=True, timeout=0.25)
        ) as probe:
            self.identity = database_identity(probe, project)
        self.db = sqlite3.connect(
            uri + "?mode=rw", uri=True, isolation_level=None, timeout=0.25
        )
        self.db.row_factory = sqlite3.Row
        self.db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        if self.db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raise ValueError("Expected WAL")
        for setting in ("foreign_keys=ON", "synchronous=FULL", "wal_autocheckpoint=0"):
            self.db.execute("PRAGMA " + setting)
        self.db.execute("PRAGMA busy_timeout=0")

    @property
    def machine_id(self):
        return self._machine_id

    @machine_id.setter
    def machine_id(self, value):
        from .claims import Here

        self._machine_id = value and Here(value, self.root.parents[1], self.project)

    def close(self):
        self.db.close()

    @contextmanager
    def read(self):
        self.db.execute("BEGIN")
        try:
            yield self.db
        finally:
            self.db.rollback()

    def checkpoint(self, limit=WAL_BYTES, tries=SHRINK_TRIES):
        """Move the log into the database without blocking writers, then shrink a large log.

        A truncate holds the write lock while it waits for readers of older data. So it runs only when little is
        left to move, waits for a short time only, and pauses between attempts to let writers in.
        """
        wal = Path(str(self.path) + "-wal")
        for attempt in range(tries):
            if attempt:
                time.sleep(SHRINK_PAUSE)
            busy, frames, done = self.db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            if not wal.exists() or wal.stat().st_size <= limit:
                break
            if busy or frames - done > SHRINK_FRAMES:
                continue
            self.db.execute(f"PRAGMA busy_timeout={int(SHRINK_HOLD * 1000)}")
            try:
                busy, frames, done = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            finally:
                self.db.execute("PRAGMA busy_timeout=0")
            if not busy:
                break
        return dict(
            busy=busy,
            frames=frames,
            checkpointed=done,
            blocked=frames > done,
            bytes=wal.stat().st_size if wal.exists() else 0,
        )

    @contextmanager
    def command(self):
        """Share the acquisition budget across intent and result commits."""
        previous = self.remaining_wait
        self.remaining_wait = WAIT_SECONDS if previous is None else previous
        try:
            yield
        finally:
            if previous is None:
                self.remaining_wait = None

    def _begin(self, deadline):
        first = now()
        end = min(
            first + (WAIT_SECONDS if self.remaining_wait is None else self.remaining_wait),
            deadline,
        )
        retries = 0
        while not retries or now() < end:
            try:
                self.db.execute("BEGIN IMMEDIATE")
                acquired = now()
                if self.remaining_wait is not None:
                    self.remaining_wait = max(
                        0, self.remaining_wait - (acquired - first)
                    )
                return first, acquired, retries
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode & 255 not in (
                    sqlite3.SQLITE_BUSY,
                    sqlite3.SQLITE_LOCKED,
                ):
                    raise
                retries += 1
                cap = 0.001 * 2 ** min(retries - 1, 4)
                time.sleep(min(random.uniform(cap / 2, cap), max(0, end - now())))
        raise Failure(
            "STATE_BUSY",
            message=f"Another process held the database for {now() - first:.1f} s",
            elapsed=now() - first,
            retries=retries,
            project=self.project,
            path=str(self.path),
            next="The database did not change. Run the command again. If it repeats, look for a paused aos process or container",
        )

    def write(
        self,
        handler,
        *,
        deadline=float("inf"),
        call=None,
        actor="system",
        operator=False,
    ):
        call = call or self.invocation or uid()
        with self.command():
            for attempt in range(1, TRIES + 1):
                try:
                    return self._write_once(handler, deadline, call, actor, operator)
                except Failure as exc:
                    # A size limit fails again. A time limit usually does not.
                    if (
                        exc.code != "BUDGET"
                        or "bound" in exc.details
                        or attempt == TRIES
                        or not self.remaining_wait
                        or now() >= deadline
                    ):
                        # A repeated command would also repeat its earlier writes.
                        if self.saved and "bound" not in exc.details and exc.code in ("BUDGET", "STATE_BUSY"):
                            exc.details["next"] = SAVED
                        raise

    def _write_once(self, handler, deadline, call, actor, operator):
        db = self.db
        first = now()
        acquired = prepared = None
        outcome = "rollback"
        retries = 0
        try:
            first, acquired, retries = self._begin(deadline)
            end = min(deadline, acquired + HOLD_SECONDS)
            started = cpu()
            db.set_progress_handler(
                lambda: cpu() - started >= WORK_SECONDS or now() >= end, 500
            )
            if database_identity(db, self.project) != self.identity:
                raise Failure("FENCED")
            tx = Tx(db, self.project, call, actor, operator)
            tx.routing = self.routing
            tx.machine_id = self.machine_id
            if self.machine_id:
                # A decision reads the machine records of this moment, not those of an earlier turn.
                self.machine_id.until = 0
            result = handler(tx)
            tx.flush()
            db.set_progress_handler(None, 0)
            if cpu() - started >= WORK_SECONDS or now() >= end:
                raise over_budget(cpu() - started, now() - acquired)
            prepared = now()
            db.commit()
            outcome = "committed"
            self.saved = self.saved or bool(tx.events)
            self.wake_targets.update(tx.wake_targets)
            self.told.update(tx.told)
        except Failure as exc:
            outcome = exc.code
            retries = exc.details.get("retries", retries)
            if acquired is None:
                self.remaining_wait = 0
            raise
        except (sqlite3.Error, OSError) as exc:
            code = getattr(exc, "sqlite_errorcode", 0)
            if code == sqlite3.SQLITE_INTERRUPT:
                outcome = "BUDGET"
                raise over_budget(cpu() - started, now() - acquired) from exc
            full = (
                code == sqlite3.SQLITE_FULL or getattr(exc, "errno", 0) == errno.ENOSPC
            )
            outcome = "STATE_FULL" if full else "STORAGE"
            raise Failure(
                outcome, path=str(self.path), unknown=prepared is not None and not full
            ) from exc
        finally:
            ended = now()
            db.set_progress_handler(None, 0)
            if db.in_transaction:
                db.rollback()
            if self.timing:
                self.timing(first, acquired, prepared, ended, retries, outcome)
        if self.history and tx.events:
            try:
                self.history.offer(tx.events)
            except Exception:
                # Observers cannot invalidate a commit.
                pass
        return result

"""Disposable per-clone projections. No cache result authorizes a forge write."""

import json
import math
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from aos.native import accounts as _accounts
from aos.observe import files as _files

from . import state as _state

_LEASE_SECONDS = 30


@dataclass(frozen=True)
class Observation:
    facts: dict
    observed: float
    etag: str | None = None


@dataclass(frozen=True)
class Refresh:
    subject: str
    state: Literal["cached", "busy", "owner", "direct"]
    previous: Observation | None = None
    token: str | None = None
    retry_at: float | None = None


def _payload(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise TypeError("invalid cache record")
    return data


def _emit_commit():
    try:
        from aos.observe import trace

        trace.event("state.commit", outcome="committed")
    except Exception:  # noqa: BLE001, S110
        pass


class Cache:
    """Use a host-qualified immutable repository ID and kind-qualified subjects.

    Reads miss and writes return false on storage failure. The most recent gap
    remains visible in error even after recovery. Times are Unix seconds.
    """

    def __init__(self, path: Path | None, repository: str):
        self.path = path
        self.repository = repository
        self.error = None if path else "git common directory unavailable"

    @classmethod
    def for_checkout(cls, checkout: Path, repository: str):
        try:
            gitdir, common = _accounts.directories(str(checkout))
            if not os.path.isdir(gitdir):
                return cls(None, repository)
            return cls(Path(common) / "aos" / "state.sqlite", repository)
        except (OSError, ValueError):
            pass
        return cls(None, repository)

    def _run(self, operation, *, write=False):
        if self.path is None:
            return None
        result = None
        try:
            _files.prepare(self.path.parent, name=self.path.name)
            # A writable SQLite connection may checkpoint a foreign WAL on close.
            with self.path.open("rb") as stream:
                header = stream.read(72)
            if header and header[68:72] != _state.STATE_ID.to_bytes(4, "big"):
                self.error = "foreign database"
                return None
            with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if (
                    app_id == 0
                    and version == 0
                    and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
                ):
                    db.executescript(_state.INIT_SQL)
                    app_id = db.execute("PRAGMA application_id").fetchone()[0]
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                if app_id != _state.STATE_ID or version != _state.STATE_VERSION:
                    self.error = "foreign database"
                    return None
                # Retry if initialization committed but the switch to WAL was interrupted.
                if (
                    db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
                    and db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal"
                ):
                    self.error = "WAL unavailable"
                    return None
                before = db.total_changes
                if write:
                    db.execute("BEGIN IMMEDIATE")
                result = operation(db)
                changed = db.total_changes > before
                if changed:
                    _state.prune_changes(db)
        except (
            sqlite3.Error,
            OSError,
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
        ) as exc:
            self.error = type(exc).__name__
            return None
        if changed:
            _emit_commit()
        return result

    def _observation(self, db, subject):
        row = db.execute(
            "SELECT payload, observed, etag FROM observations WHERE repo=? AND subject=?",
            (self.repository, subject),
        ).fetchone()
        if row:
            try:
                return Observation(_payload(row[0]), row[1], row[2])
            except (ValueError, TypeError, RecursionError):
                self.error = "invalid observation"
        return None

    def observation(self, subject: str) -> Observation | None:
        return self._run(lambda db: self._observation(db, subject))

    def begin_refresh(self, subject: str, *, now: float, max_age: float) -> Refresh:
        """Only owner/direct should fetch. Busy readers retry by retry_at.

        Use previous.etag for conditional reads. On storage failure read directly
        without waiting or publishing an unfenced result.
        """

        def claim(db):
            previous = self._observation(db, subject)
            if previous and 0 <= now - previous.observed < max_age:
                return Refresh(subject, "cached", previous)
            key = self.repository, subject
            row = db.execute(
                "SELECT expires FROM refreshes WHERE repo=? AND subject=?", key
            ).fetchone()
            # Concurrent callers can sample now before the winner. Allow skew
            # but never let a future timestamp hide work indefinitely.
            if row and now < row[0] <= now + 2 * _LEASE_SECONDS:
                return Refresh(subject, "busy", previous, retry_at=row[0])
            if not db.in_transaction:
                # Recheck under the write lock before electing a new owner.
                db.execute("BEGIN IMMEDIATE")
                return claim(db)
            token = uuid4().hex
            db.execute(
                "INSERT INTO refreshes(repo,subject,token,expires) VALUES(?,?,?,?)"
                " ON CONFLICT(repo,subject) DO UPDATE SET"
                " token=excluded.token,expires=excluded.expires",
                (self.repository, subject, token, now + _LEASE_SECONDS),
            )
            return Refresh(subject, "owner", previous, token)

        return self._run(claim) or Refresh(subject, "direct")

    def finish_refresh(self, refresh: Refresh, complete: Observation | None) -> bool:
        """Release on partial/failed reads with None, preserving last complete facts.

        For an unchanged conditional read supply the previous facts with a
        refreshed observation time. A displaced owner cannot replace newer data.
        """

        def publish(db):
            key = self.repository, refresh.subject
            if not db.execute(
                "DELETE FROM refreshes WHERE repo=? AND subject=? AND token=?",
                (*key, refresh.token),
            ).rowcount:
                return False
            if complete is not None:
                db.execute(
                    "INSERT INTO observations(repo,subject,observed,etag,payload)"
                    " VALUES(?,?,?,?,?)"
                    " ON CONFLICT(repo,subject) DO UPDATE SET"
                    " observed=excluded.observed,etag=excluded.etag,"
                    "payload=excluded.payload",
                    (
                        *key,
                        complete.observed,
                        complete.etag,
                        json.dumps(complete.facts, allow_nan=False),
                    ),
                )
            return True

        return bool(self._run(publish, write=True))

    def _get(self, query, *key, numeric=False):
        def read(db):
            row = db.execute(query, (self.repository, *key)).fetchone()
            if row:
                return float(row[0]) if numeric else _payload(row[0])
            return None

        return self._run(read)

    def _put(self, query, *values, payload=None):
        def write(db):
            params = (self.repository, *values)
            if payload is not None:
                params += (json.dumps(payload, allow_nan=False),)
            db.execute(query, params)
            return True

        return bool(self._run(write, write=True))

    def save_revision(self, sha: str, policy: str, facts: dict) -> bool:
        if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha) or not policy:
            return False
        return self._put(
            "INSERT INTO revisions(repo,sha,policy,payload) VALUES(?,?,?,?)"
            " ON CONFLICT(repo,sha,policy) DO UPDATE SET payload=excluded.payload",
            sha,
            policy,
            payload=facts,
        )

    def revision(self, sha: str, policy: str):
        return self._get(
            "SELECT payload FROM revisions WHERE repo=? AND sha=? AND policy=?",
            sha,
            policy,
        )

    def set_timer(
        self, subject: str, name: str, stamp: float, *, earliest=False
    ) -> bool:
        update = "min(stamp,excluded.stamp)" if earliest else "excluded.stamp"
        return math.isfinite(stamp) and self._put(
            f"INSERT INTO timers(repo,subject,name,stamp) VALUES(?,?,?,?)"
            f" ON CONFLICT(repo,subject,name) DO UPDATE SET stamp={update}",
            subject,
            name,
            stamp,
        )

    def timer(self, subject: str, name: str):
        return self._get(
            "SELECT stamp FROM timers WHERE repo=? AND subject=? AND name=?",
            subject,
            name,
            numeric=True,
        )

    def delivered(
        self, scope: str, observer: str, fingerprint: str, *, remind: float
    ) -> bool:
        return (
            bool(observer)
            and math.isfinite(remind)
            and self._put(
                "INSERT INTO deliveries(repo,scope,observer,fingerprint,remind)"
                " VALUES(?,?,?,?,?)"
                " ON CONFLICT(repo,scope,observer,fingerprint)"
                " DO UPDATE SET remind=excluded.remind",
                scope,
                observer,
                fingerprint,
                remind,
            )
        )

    def suppressed(
        self, scope: str, observer: str, fingerprint: str, *, now: float
    ) -> bool:
        deadline = self._get(
            "SELECT remind FROM deliveries"
            " WHERE repo=? AND scope=? AND observer=? AND fingerprint=?",
            scope,
            observer,
            fingerprint,
            numeric=True,
        )
        return deadline is not None and math.isfinite(deadline) and now < deadline

    def lost_delivery(self, scope: str, observer: str, fingerprint: str) -> bool:
        """A known lost result should be eligible again on the next watch."""
        return self._put(
            "DELETE FROM deliveries WHERE repo=? AND scope=? AND observer=? AND fingerprint=?",
            scope,
            observer,
            fingerprint,
        )

    def save_receipt(self, attempt: str, receipt: dict) -> bool:
        return self._put(
            "INSERT INTO receipts(repo,attempt,payload) VALUES(?,?,?)"
            " ON CONFLICT(repo,attempt) DO UPDATE SET payload=excluded.payload",
            attempt,
            payload=receipt,
        )

    def receipt(self, attempt: str):
        return self._get(
            "SELECT payload FROM receipts WHERE repo=? AND attempt=?", attempt
        )

    def save_routing(self, subject: str, routing: dict) -> bool:
        return self._put(
            "INSERT INTO routing(repo,subject,payload) VALUES(?,?,?)"
            " ON CONFLICT(repo,subject) DO UPDATE SET payload=excluded.payload",
            subject,
            payload=routing,
        )

    def routing(self, subject: str):
        return self._get(
            "SELECT payload FROM routing WHERE repo=? AND subject=?", subject
        )

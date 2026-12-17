"""Protect the old v0.8.5 writer with a verified backup and fleet.lock."""

import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from aos.core.preflight import migration_source

from .snapshot import fingerprint, load, report, require


@contextmanager
def locked(root):
    """Match aos_seatrec.locked(fleet.json), also taken by the mailbox writer."""
    require(root.is_dir() and not root.is_symlink(), "invalid_source")
    fd = os.open(root / "fleet.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            require(False, "fleet_busy")
        yield
    finally:
        os.close(fd)


def replace(path, body):
    """Persist the new authority marker without a missing-fleet initialization gap."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        try:
            output.write(body)
            output.flush()
            os.fsync(output.fileno())
            os.replace(output.name, path)
        finally:
            Path(output.name).unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Fence:
    source: Path
    backup: Path
    authority: Path
    digest: str
    pin: str
    common: Path | None = None

    def marker(self, phase):
        # The old loader checks schema and pending before resolving a caller.
        return json.dumps(
            {
                "schema": 0,
                "pending": True,
                "cutover": phase,
                "source": self.digest,
                "pin": self.pin,
            },
            sort_keys=True,
        ).encode()

    def check(self):
        if self.common is not None:
            require(migration_source(self.common) == self.source, "ambiguous_store")
        require(
            self.backup.is_dir()
            and not self.backup.is_symlink()
            and not self.backup.resolve().is_relative_to(self.source.resolve()),
            "invalid_backup",
        )
        require(re.fullmatch("[0-9a-f]{64}", self.pin), "invalid_pin")
        require(fingerprint(self.backup) == self.digest, "backup_changed")
        require(
            not self.authority.exists() and not self.authority.is_symlink(),
            "authority_exists",
        )
        return self.source / "fleet.json"

    def prepare(self, *, receivers_stopped):
        with locked(self.source):
            current = self.check()
            require(receivers_stopped is True, "receivers_running")
            snapshot = load(self.source)
            require(snapshot.digest == self.digest, "snapshot_changed")
            require(not report(snapshot)["blockers"], "unresolved_work")
            require(
                any(
                    m["op"] == "control"
                    and m["scope"] == "fleet"
                    and m["target"] == "*"
                    and m["slot"] == "pause"
                    for m in snapshot.mail
                ),
                "pause_required",
            )
            replace(current, self.marker("staged"))

    def rollback(self):
        """Reopen the old writer only before the irreversible cutover boundary."""
        with locked(self.source):
            current, original = self.verify("staged")
            replace(current, original)

    def verify(self, phase):
        """Caller holds fleet.lock. Refuse any drift in source or backup."""
        current = self.check()
        require(
            not current.is_symlink() and current.read_bytes() == self.marker(phase),
            "stale_fence",
        )
        original = (self.backup / "fleet.json").read_bytes()
        require(
            fingerprint(self.backup, fleet_override=original) == self.digest,
            "backup_changed",
        )
        require(
            fingerprint(self.source, fleet_override=original) == self.digest,
            "source_changed",
        )
        return current, original

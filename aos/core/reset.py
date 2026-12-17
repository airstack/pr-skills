"""Replace an enrolled local fleet without ever removing the active path."""

import fcntl
import os
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp
from uuid import UUID

import msgspec

from . import enrollment
from .api import Refused
from .registry import digest
from .upgrade import preview as revisions


@contextmanager
def lock(path, *, exclusive=False, reason="fleet.reset_in_progress"):
    """Use the stable Git common directory across both sides of the swap."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused(reason) from exc
        yield fd
    finally:
        os.close(fd)


def _configuration(root):
    files = {}
    for name in ("plugins.json", "watch.env"):
        path = root / name
        if path.is_symlink():
            raise Refused("reset.linked_configuration")
        if path.exists():
            files[name] = path.read_bytes()
    return files


def _preview(root, registry, files):
    repo, node = enrollment.inspect(root, registry.pin)
    path = root / "state.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        enrollment.check(root, db, registry.pin)
        rev = revisions(db, registry.pin)
        counts = Counter()
        seats = 0
        for key, body in db.execute(
            "SELECT key,body FROM resource WHERE body IS NOT NULL"
        ):
            kind = key.partition("/")[0]
            counts[kind] += 1
            if kind == "seat" and msgspec.json.decode(body).get("active"):
                seats += 1
        pending = db.execute("SELECT count(*) FROM pending").fetchone()[0]
    plan = {
        "repository": repo,
        "node": node,
        "directory": str(root),
        "fleet": rev["fleet"],
        "revision": rev["rev"],
        "active_seats": seats,
        "pending_wakes": pending,
        "resources": dict(sorted(counts.items())),
        "history": (root / "events.sqlite").exists(),
    }
    hashes = {key: sha256(data).hexdigest() for key, data in files.items()}
    plan["digest"] = digest(["fleet.reset", plan, rev, hashes])
    return plan


def _exchange(root, other):
    """Linux renameat2 either swaps both directories or leaves both untouched."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "renameat2"):
        raise Refused("reset.atomic_exchange_unavailable")
    at_fdcwd, exchange = -100, 2
    if libc.renameat2(
        at_fdcwd, os.fsencode(root), at_fdcwd, os.fsencode(other), exchange
    ):
        raise OSError(
            ctypes.get_errno(), "Atomic fleet reset failed. Original fleet unchanged."
        )


def reset(workspace, expected=None):
    with lock(
        workspace.root.parent, exclusive=expected is not None, reason="reset.busy"
    ):
        return _reset(workspace, expected)


def _reset(workspace, expected):
    root = workspace.root
    enrollment.inspect(root)
    files = _configuration(root)
    registry = workspace.registry(files.get("plugins.json"))
    plan = _preview(root, registry, files)
    if expected is None:
        return {
            "action": "preview",
            **plan,
            "warning": "Archives all local fleet state and diagnostics. Seats, holds and outstanding work will not carry over. External work and GitHub are unchanged.",
            "next": "Reconcile external work. Stop receivers and writers. Run aos --operator service watcher stop, then preview again if state changed.",
            "confirm": f"aos --operator fleet reset --apply {plan['digest']} --stopped",
        }
    if expected != plan["digest"]:
        raise Refused("reset.preview_changed")
    with lock(root, exclusive=True, reason="reset.publisher_busy"):
        owner = root / "owner.lock"
        if owner.is_symlink():
            raise Refused("reset.invalid_watcher_lock")
        if not owner.exists():
            owner.touch(mode=0o600)
        with lock(owner, exclusive=True, reason="reset.stop_watcher"):
            parent = Path(
                mkdtemp(dir=root.parent, prefix=f"aos-backup-{UUID(plan['fleet'])}-")
            )
            backup = parent / "aos"
            fresh = enrollment.stage(
                backup,
                root,
                plan["repository"],
                plan["node"],
                registry,
                workspace.decode,
            )
            for name, data in files.items():
                (backup / name).write_bytes(data)
            if _preview(root, registry, _configuration(root))["digest"] != expected:
                raise Refused("reset.preview_changed")
            # Sync the unpublished marker, database and local configuration first.
            for item in (*backup.iterdir(), backup, parent, root.parent):
                fd = os.open(item, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            _exchange(root, backup)
            for path in (parent, root.parent):
                fd = os.open(path, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            return {
                "action": "reset",
                "repository": plan["repository"],
                "previous": plan["fleet"],
                "fleet": fresh["fleet"],
                "backup": str(backup),
            }

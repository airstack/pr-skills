"""Read-only SQLite snapshots shared by the local inspector and collector."""

import os
import sqlite3
from contextlib import closing, contextmanager


def identity(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def reader(path):
    # SQLite can create sidecars even with mode=ro on a closed WAL database.
    # A closed database is read immutable, with a race check at the end.
    journal = path.with_name(path.name + "-journal")
    if os.path.lexists(journal):
        raise OSError("Rollback journal requires a writer to verify recovery")
    wal = path.with_name(path.name + "-wal")
    shm = path.with_name(path.name + "-shm")
    if any(p.is_symlink() for p in (path, wal, shm)):
        raise ValueError("Unexpected database symlink")
    closed = not wal.exists() and not shm.exists()
    if not closed and not (wal.is_file() and shm.is_file()):
        raise OSError("WAL transition")
    stamp = identity(path)
    uri = path.as_uri() + "?mode=ro" + ("&immutable=1" if closed else "")
    with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db
    if (
        os.path.lexists(journal)
        or closed
        and (stamp != identity(path) or wal.exists() or shm.exists())
    ):
        raise OSError("snapshot changed")

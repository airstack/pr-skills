import fcntl
lazy import hashlib
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass

from .store import Failure, uid
from .location import check, mounts

MAX_BYTES = 1 << 20


@dataclass(frozen=True)
class File:
    id: str
    name: str
    digest: str
    size: int


def stripe_for(revision):
    # Fixed stripes avoid unbounded lock files and unlink/reopen races.
    return hashlib.sha256(revision.encode()).hexdigest()[:2]


@contextmanager
def lock(root, revision, wait=True):
    stripe = stripe_for(revision)
    path = root / "messages" / ("lock-" + stripe)
    with os.fdopen(
        os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+"
    ) as handle:
        start = time.monotonic()
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    raise
                if time.monotonic() - start >= 0.25:
                    raise Failure(
                        "STATE_BUSY",
                        path=str(path),
                        elapsed=time.monotonic() - start,
                        next="Resume paused publisher and retry",
                    )
                time.sleep(0.001)
        yield


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def verify(path, digest, size):
    check(path, mounts())
    if not path.is_file() or path.stat().st_size != size or size > MAX_BYTES:
        raise Failure("STORAGE", path=str(path))
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise Failure("STORAGE", path=str(path))
    return data


def read(store, file):
    row = store.db.execute("SELECT * FROM files WHERE id=?", (file,)).fetchone()
    if not row:
        raise Failure("STORAGE")
    if row["retired"]:
        raise Failure("STORAGE", reason="retired")
    return verify(store.root / row["name"], row["digest"], row["size"])


def attachment(store, key):
    row = store.db.execute(
        "SELECT name,digest,size,retired FROM files WHERE id=? AND kind='attachment'",
        (key,),
    ).fetchone()
    if not row:
        raise Failure("NOT_FOUND", message=f"Unknown attachment {key}", next="aos inbox read")
    if row["retired"] is not None:
        raise Failure(
            "NOT_FOUND", reason="pruned",
            message=f"Attachment {key} was pruned after attachment_days", next="aos config",
        )
    path = store.root / row["name"]
    try:
        return verify(path, row["digest"], row["size"]), row["digest"]
    except (ValueError, OSError) as exc:
        raise Failure("STORAGE", path=str(path)) from exc


@contextmanager
def publish(store, subject, previous, body, attachments=()):
    if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", subject) or previous < 0:
        raise ValueError("Invalid revision")
    if len(attachments) > 8 or sum(map(len, (body, *attachments))) > MAX_BYTES:
        raise ValueError("Payload exceeds bound")
    revision = f"{subject}.r{previous + 1}"
    root = store.root
    with lock(root, revision):
        files = []
        created = []
        try:
            for i, data in enumerate((body, *attachments)):
                key = uid()
                name = (
                    "messages/attachments/" + revision + "." + key
                    if i
                    else "messages/bodies/" + revision
                )
                path = root / name
                check(path, mounts())
                if path.exists():
                    if store.db.execute(
                        "SELECT 1 FROM revisions WHERE subject=? AND rev=?",
                        (subject, previous + 1),
                    ).fetchone():
                        raise Failure("CONFLICT")
                    if store.db.execute(
                        "SELECT 1 FROM files WHERE name=?", (name,)
                    ).fetchone():
                        raise Failure("STORAGE", path=str(path))
                    path.unlink()
                stage = path.with_name(path.name + ".stage")
                if stage.exists():
                    check(stage, mounts())
                    stage.unlink()
                created.append(stage)
                digest = hashlib.sha256(data).hexdigest()
                with stage.open("x+b") as out:
                    os.fchmod(out.fileno(), 0o600)
                    out.write(data)
                    out.seek(0)
                    if out.read() != data:
                        raise Failure("STORAGE")
                    os.fsync(out.fileno())
                os.link(stage, path)
                created.append(path)
                stage.unlink()
                sync_dir(path.parent)
                files.append(File(key, name, digest, len(data)))
            yield tuple(files)
        except BaseException:
            # A caller can fail after commit. Never remove a referenced file.
            for path in reversed(created):
                name = str(path.relative_to(root))
                if not store.db.execute(
                    "SELECT 1 FROM files WHERE name=?", (name,)
                ).fetchone():
                    path.unlink(missing_ok=True)
            raise


def collect(store, grace=3600):
    root = store.root
    cutoff = time.time() - grace
    with (root / "messages/gc").open("ab") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        for folder in ("bodies", "attachments"):
            for path in (root / "messages" / folder).iterdir():
                match = re.fullmatch(
                    r"([\w-]+\.r\d+)(?:\.[0-9a-f]{32})?(?:\.stage)?", path.name
                )
                if not match:
                    continue
                try:
                    with lock(root, match[1], False):
                        if path.is_symlink() or path.stat().st_mtime >= cutoff:
                            continue
                        row = store.db.execute(
                            "SELECT 1 FROM files WHERE name=? AND retired IS NULL",
                            (str(path.relative_to(root)),),
                        ).fetchone()
                        if not row:
                            path.unlink()
                except (BlockingIOError, FileNotFoundError):
                    continue

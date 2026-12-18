"""Private bounded JSONL diagnostic segments.

One segment per writer process. Callers filter levels before calling append().
Redaction happens here before any bytes reach disk.
"""

import json
import os
import stat
import time
from pathlib import Path
from threading import Lock

from .trace import _attributes

_MAX_TOTAL_BYTES = 32 * 1024 * 1024  # 32 MiB across all segments in logs/
_MAX_AGE_SECONDS = 24 * 3600  # 24 hours

_PREFIX = "seg_"

_lock = Lock()
_writers: dict[str, "_Writer"] = {}  # resolved directory path -> active writer


class _Writer:
    def __init__(self, path: Path) -> None:
        self.path = path
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self._fd = fd
        st = os.fstat(fd)
        self._identity = (st.st_dev, st.st_ino)
        self._offset = 0

    @property
    def segment(self) -> str:
        return self.path.name

    def write(self, line: bytes) -> "tuple[int, int] | None":
        """Append line. Returns (offset, length) on success, None on failure."""
        if self._fd < 0:
            return None
        try:
            st = os.stat(str(self.path))
            if (st.st_dev, st.st_ino) != self._identity:
                return None
        except OSError:
            return None
        try:
            offset = self._offset
            written = os.write(self._fd, line)
            self._offset += written
            if written != len(line):
                return None
            return offset, written
        except OSError:
            return None

    def close(self) -> None:
        if self._fd >= 0:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = -1


def _private(path):
    st = path.lstat()
    return (
        stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077
    )


def _logs_dir(directory: Path) -> Path:
    return directory / "logs"


def _ensure_logs_dir(directory: Path) -> "Path | None":
    logs = _logs_dir(directory)
    try:
        logs.mkdir(mode=0o700, parents=True, exist_ok=True)
        return logs if _private(logs) else None
    except OSError:
        return None


def _segment_name() -> str:
    ts = int(time.time() * 1_000_000)
    pid = os.getpid()
    rand = int.from_bytes(os.urandom(3), "big")
    return f"{_PREFIX}{ts:020d}_{pid:x}_{rand:06x}.jsonl"


def expire(directory):
    logs = Path(directory) / "logs"
    if _private(logs):
        _prune(logs)


def _prune(logs: Path) -> None:
    """Remove segments older than max age or when total exceeds size limit."""
    try:
        entries = []
        for name in os.listdir(str(logs)):
            if not name.startswith(_PREFIX):
                continue
            path = logs / name
            try:
                st = path.lstat()
                if stat.S_ISREG(st.st_mode):
                    entries.append((st.st_mtime, path, st.st_size))
            except OSError:
                pass
        entries.sort()
        cutoff = time.time() - _MAX_AGE_SECONDS
        total = sum(size for _, _, size in entries)
        for mtime, path, size in entries:
            if mtime < cutoff or total > _MAX_TOTAL_BYTES:
                try:
                    os.unlink(str(path))
                    total -= size
                except OSError:
                    pass
    except OSError:
        pass


def _get_writer(directory: Path) -> "_Writer | None":
    key = str(directory.resolve())
    entry = _writers.get(key)
    if entry is not None:
        try:
            st = os.stat(str(entry.path))
            if (
                (st.st_dev, st.st_ino) == entry._identity
                and entry._offset < 1024 * 1024
                and _private(entry.path.parent)
            ):
                return entry
        except OSError:
            pass
        entry.close()
        del _writers[key]
    logs = _ensure_logs_dir(directory)
    if logs is None:
        return None
    _prune(logs)
    path = logs / _segment_name()
    try:
        writer = _Writer(path)
        _writers[key] = writer
        return writer
    except OSError:
        return None


def _redact(fields: dict) -> "tuple[dict, bool]":
    """Filter to allowlisted field names. Returns (kept, any_dropped)."""
    kept = _attributes(fields)
    return kept, len(kept) < len(fields)


def append(
    directory: Path,
    *,
    trace_id: bytes,
    span_id: bytes,
    at_us: int,
    component: str,
    severity: str,
    sequence: int,
    name: str,
    fields: dict,
) -> "tuple[str, int, int] | None":
    """Write one event to the current segment.

    Returns (segment, offset, length) on success, None if unavailable.
    directory is the common/aos directory; logs/ is written under it.
    """
    safe_fields, was_redacted = _redact(fields)
    record: dict = {
        "trace_id": trace_id.hex(),
        "span_id": span_id.hex(),
        "at_us": at_us,
        "component": component,
        "severity": severity,
        "sequence": sequence,
        "name": name,
        "fields": safe_fields,
    }
    if was_redacted:
        record["_redacted"] = True
    line = (json.dumps(record, separators=(",", ":")) + "\n").encode()
    with _lock:
        writer = _get_writer(Path(directory))
        if writer is None:
            return None
        result = writer.write(line)
        if result is None:
            return None
        offset, length = result
        return writer.segment, offset, length


def read(
    directory: Path,
    segment: str,
    offset: int,
    length: int,
) -> "bytes | None":
    """Retrieve bytes from a segment with identity verification.

    Verifies the file is a regular owner-only file, not a symlink.
    Returns None for expired, missing, or malformed segments.
    """
    path = _logs_dir(directory) / segment
    try:
        if (
            not _private(path.parent)
            or segment != path.name
            or not segment.startswith(_PREFIX)
            or length > 65536
        ):
            return None
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if st.st_uid != os.getuid():
            return None
        if stat.S_IMODE(st.st_mode) != 0o600:
            return None
        if offset < 0 or length <= 0 or offset + length > st.st_size:
            return None
        os.lseek(fd, offset, os.SEEK_SET)
        data = b""
        remaining = length
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                return None
            data += chunk
            remaining -= len(chunk)
    finally:
        os.close(fd)
    if len(data) != length:
        return None
    if not data.endswith(b"\n"):
        return None
    return data

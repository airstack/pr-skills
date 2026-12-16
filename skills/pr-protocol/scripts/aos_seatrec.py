#!/usr/bin/env python3
"""aos_seatrec.py — the seat records, with the standard library only (#150).

The seat hook loads this module on every event, so it imports no fleet module at load time and starts no process.
`aos_seats` imports these names and keeps them as its own (`aos_seats.load` and the rest).

- A seat record is one JSON file per session under `<AOS_DIR>/fleet/seats/`. The directory comes from files only
  (`AOS_SEATS_DIR`, else `aos_env.aos_dir`), never from `aos-workspace.sh`. Every write holds a lock and goes through
  a temp file and `os.replace`.
- The lock is `fcntl.flock` on POSIX and `msvcrt.locking` on Windows, with the same timeout.
- The harness process (#140): each hook write puts the harness's process id and start time in the record (`pid`,
  `pidStart`). The hook's parent is a shell; the harness is the first process above it that is not a shell, at most
  4 steps up. Linux reads `/proc`. Elsewhere, or when a read fails, the record has no `pid`, and its state is
  "unverified" while it is new (`state`). Never `os.kill(pid, 0)`: on Windows it ends the process.

CLI (exit 0 = done, 2 = usage or a broken read):

    aos_seatrec.py stale-trees [<dir>]   one line per worktree whose skills lock has an older tag than the primary
                                         checkout's: SKILLS|stale|<tree>|tree=<tag>|primary=<tag> (#149)
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = 1
TAIL_BYTES = 256 * 1024
# The max when a record has none (a record from an older hook). test_aos_seats.py checks it equals
# aos_models.COMPACT_MAX_FACTOR: this module must not import aos_models.
MAX_FACTOR = 1.2
PRUNE_DAYS = 7
UNVERIFIED_S = 30 * 60  # a record with no pid counts as a possible second session for this long (#140)
SHELLS = {"sh", "bash", "dash", "zsh", "fish", "ksh", "cmd.exe", "powershell.exe", "pwsh", "pwsh.exe"}
WALK_STEPS = 4


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def age_s(value, now: float | None = None) -> float | None:
    """Seconds since an ISO time; None when it does not parse."""
    t = parse_iso(value) if value else None
    return None if t is None else (now or time.time()) - t.timestamp()


# --- the directory --------------------------------------------------------


def seats_dir(make: bool = True) -> Path:
    """`AOS_SEATS_DIR`, else `<AOS_DIR>/fleet/seats` of this script's checkout. From files only: no process."""
    override = os.environ.get("AOS_SEATS_DIR")
    if override:
        d = Path(override)
    else:
        sys.path.insert(0, str(HERE))
        import aos_env  # standard library only

        d = aos_env.aos_dir(HERE) / "fleet" / "seats"
    if make:
        d.mkdir(parents=True, exist_ok=True)
    return d


def record_path(session: str, d: Path | None = None) -> Path:
    if not re.fullmatch(r"[\w-]+", session):
        raise ValueError(f"not a session id: {session!r}")
    return (d or seats_dir()) / f"{session}.json"


# --- read and write -------------------------------------------------------


def load(path: Path) -> dict:
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path: Path, rec: dict) -> None:
    rec["v"] = VERSION
    rec["updated"] = now_iso()
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(rec, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _try_lock(fd: int) -> bool:
    if os.name == "nt":
        import errno
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)

        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            return False
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def acquire(fd: int, timeout: float | None = 0) -> bool:
    """Lock byte zero on Windows or the file on POSIX until close. None waits indefinitely."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while not _try_lock(fd):
        if deadline is not None and time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
    return True


@contextmanager
def locked(path: Path, timeout: float = 2.0):
    """Hold the record's lock for one read-modify-write. Gives up after `timeout` with TimeoutError (the hook fails
    open). Closing the file frees the lock on both platforms."""
    lock = path.with_suffix(".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if not acquire(fd, timeout):
            raise TimeoutError(f"lock busy: {lock}")
        yield
    finally:
        os.close(fd)


def prune(d: Path, now: float | None = None) -> None:
    """Delete seat records not written for PRUNE_DAYS."""
    cutoff = (now or time.time()) - PRUNE_DAYS * 86400
    for p in d.glob("*.json"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                p.with_suffix(".lock").unlink(missing_ok=True)
        except OSError:
            pass


# --- the context size -----------------------------------------------------


def _ctx(usage: dict) -> int:
    return sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def context_size(transcript: Path, tail: int = TAIL_BYTES) -> int | None:
    """The context size at the session's last main-thread turn; None when the tail holds no turn.

    A compaction after the last turn resets it to the compaction's postTokens. The format is Claude Code's
    transcript: a later harness adapter brings its own reader.
    """
    try:
        with transcript.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail))
            data = f.read()
    except OSError:
        return None
    lines = data.split(b"\n")
    if size > tail:
        lines = lines[1:]  # the first line is cut
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if e.get("type") == "system" and e.get("subtype") == "compact_boundary":
            return (e.get("compactMetadata") or {}).get("postTokens") or 0
        if e.get("type") == "assistant" and not e.get("isSidechain"):
            msg = e.get("message") or {}
            # An interrupt or an API error writes a `<synthetic>` turn with all-zero usage: not a size.
            size = _ctx(msg.get("usage") or {})
            if size and msg.get("model") != "<synthetic>":
                return size
    return None


# --- the harness process (#140) -------------------------------------------


def _proc_stat(pid: int) -> tuple[str, int, int] | None:
    """(name, parent id, start time) of a process; None when it is gone or this platform has no reader.

    Linux: `/proc/<pid>/stat`. macOS and Windows readers come later (#153): until then, None.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # `pid (name) state ppid ...`: the name may hold spaces and `)`, so split at the last `)`.
    head, _, rest = raw.rpartition(")")
    fields = rest.split()
    try:
        return head.split("(", 1)[1], int(fields[1]), int(fields[19])
    except (IndexError, ValueError):
        return None


def harness_process(start: int | None = None) -> tuple[int, int] | None:
    """(pid, start time) of the harness: the first process above the hook that is not a shell. None when it cannot
    be read: the record then has no `pid`."""
    pid = start if start is not None else os.getppid()
    for _ in range(WALK_STEPS):
        st = _proc_stat(pid)
        if st is None:
            return None
        name, parent, started = st
        if Path(name).name.lower() not in SHELLS:
            return pid, started
        pid = parent
    return None


def stamp(rec: dict) -> None:
    """Put the harness's pid and start time in the record; drop them when they cannot be read."""
    try:
        found = harness_process()
    except Exception:  # noqa: BLE001 — a failed read leaves the record unverified, never breaks the hook
        found = None
    if found:
        rec["pid"], rec["pidStart"] = found
    else:
        rec.pop("pid", None)
        rec.pop("pidStart", None)


def state(rec: dict, now: float | None = None) -> str:
    """ "live", "unverified" or "gone" (#140, the table in the batch 1.1 spec, §4).

    live: its pid runs with the same start time. gone: its pid is not running, or runs with another start time (a
    reused id), or it has no pid and is older than UNVERIFIED_S. unverified: no pid (or no reader here), written in
    the last UNVERIFIED_S.
    """
    pid, started = rec.get("pid"), rec.get("pidStart")
    if isinstance(pid, int) and isinstance(started, int) and sys.platform.startswith("linux"):
        st = _proc_stat(pid)
        return "live" if st is not None and st[2] == started else "gone"
    age = age_s(rec.get("updated"), now)
    return "unverified" if age is not None and age < UNVERIFIED_S else "gone"


def others_in_thread(d: Path, thread: str, session: str, now: float | None = None) -> list[tuple[str, str]]:
    """[(session, state)] of the other sessions' records that name `thread` and are live or unverified."""
    out = []
    if not thread:
        return out
    for p in d.glob("*.json"):
        if p.name.startswith("thread-") or p.stem == session:
            continue
        rec = load(p)
        if rec.get("thread") != thread or not rec.get("session"):
            continue
        st = state(rec, now)
        if st != "gone":
            out.append((str(rec["session"]), st))
    return out


def duplicates(d: Path, now: float | None = None) -> list[str]:
    """`SEAT|duplicate|thread=<id>|role=<role>|sessions=<a>,<b>[|unverified]`: two or more sessions whose records name
    one thread and are live or unverified (#140). A gone record never counts."""
    by_thread: dict[str, list[tuple[str, str, str]]] = {}
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        if p.name.startswith("thread-"):
            continue
        rec = load(p)
        thread, session = str(rec.get("thread") or ""), str(rec.get("session") or "")
        if not (thread and session):
            continue
        st = state(rec, now)
        if st != "gone":
            by_thread.setdefault(thread, []).append((session, st, str(rec.get("role") or "-")))
    lines = []
    for thread, recs in sorted(by_thread.items()):
        if len(recs) < 2:
            continue
        roles = sorted({r for _, _, r in recs})
        line = (f"SEAT|duplicate|thread={thread}|role={','.join(roles)}|"
                f"sessions={','.join(sorted(s for s, _, _ in recs))}")  # fmt: skip
        if any(st == "unverified" for _, st, _ in recs):
            line += "|unverified"
        lines.append(line)
    return lines


# --- stale trees (#149) ---------------------------------------------------


def lock_tag(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"^tag (\S+)$", text, re.M)
    return m.group(1) if m else ""


def version(tag: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag or "")
    return tuple(int(x) for x in m.groups()) if m else None


def worktrees(primary: Path) -> list[Path]:
    """The linked worktrees of a primary checkout, from `.git/worktrees/*/gitdir` (no git process)."""
    out = []
    for gd in sorted((primary / ".git" / "worktrees").glob("*/gitdir")):
        try:
            dot_git = Path(gd.read_text(encoding="utf-8").strip())
        except OSError:
            continue
        if not dot_git.is_absolute():
            dot_git = (gd.parent / dot_git).resolve()
        if dot_git.parent.is_dir():
            out.append(dot_git.parent)
    return out


def stale_trees(here: Path) -> list[str]:
    sys.path.insert(0, str(HERE))
    import aos_env

    primary = aos_env.primary_root(here)
    if primary is None:
        return []
    mine = lock_tag(aos_env.lock_file(primary))
    if version(mine) is None:
        return []
    lines = []
    for tree in worktrees(primary):
        theirs = lock_tag(aos_env.lock_file(tree))
        if version(theirs) is not None and version(theirs) < version(mine):
            lines.append(f"SKILLS|stale|{tree.as_posix()}|tree={theirs}|primary={mine}")
    return lines


def main(argv: list[str]) -> int:
    if argv[:1] == ["stale-trees"] and len(argv) <= 2:
        try:
            for line in stale_trees(Path(argv[1]) if len(argv) == 2 else Path.cwd()):
                print(line)
        except (OSError, ValueError) as exc:
            print(f"SKILLS|error|{type(exc).__name__}: {exc}")
            return 2
        return 0
    print("usage:" + __doc__.split("CLI", 1)[1].split("\n", 1)[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

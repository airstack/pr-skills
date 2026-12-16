"""Local fleet authority. Lock the whole operation. Never silently create state on read."""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import aos_env
import aos_seatrec


class Refused(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def key(prefix):
    return prefix + "-" + secrets.token_hex(12)


def path():
    return aos_env.aos_dir(Path.cwd()) / "fleet.json"


def managed():
    return path().exists() or aos_env.lock_file(Path.cwd()).is_file()


@contextmanager
def observed_lock(name, lock):
    channel = aos_env.shadow()
    if not channel:
        with lock:
            yield
        return
    began = time.monotonic_ns()
    acquired = False
    try:
        with lock:
            channel.acquired(name, began)
            acquired = True
            yield
    finally:
        if acquired:
            channel.released()


def save(file, data, *, before=None):
    channel = aos_env.shadow()
    with tempfile.NamedTemporaryFile(mode="w", dir=file.parent, delete=False, encoding="utf8") as tmp:
        json.dump(data, tmp, sort_keys=True, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
        if channel:
            size = channel.written(tmp)
    os.replace(tmp.name, file)
    if channel:
        channel.fleet(data, size, before)


def setting(name, default=""):
    value = os.environ.get(name)
    if value or (name == "AOS_SIGNATURE" and value is not None):
        return value
    return aos_env.config(Path.cwd()).get(name, default)


def init(repository, alias=None):
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    alias = alias or setting("AOS_MACHINE_ALIAS") or key("m")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", alias) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        raise Refused("invalid repository or public alias")
    with observed_lock("fleet", aos_seatrec.locked(file)):
        if file.exists() or any((file.parent / p).exists() for p in ("board", "active-board", "fleet/seats")):
            raise Refused("existing state: recover or migrate it")
        fleet = key("f")
        save(
            file,
            dict(
                schema=1,
                repository=repository,
                fleet=fleet,
                primary=alias,
                machine=key("m"),
                epoch=1,
                seats={},
                requests={},
                aliases={},
                history={},
                migrations=[],
            ),
        )
        return fleet


def read():
    file = path()
    if not file.exists():
        raise Refused("missing fleet state: recover, migrate or explicitly init a fresh install")
    data = json.loads(file.read_text())
    if data.get("schema") != 1 or data.get("pending"):
        raise Refused("incompatible or pending fleet schema: verify migration before use")
    for setting_name, field in (
        ("AOS_FLEET_ID", "fleet"),
        ("AOS_MACHINE_ALIAS", "primary"),
        ("AOS_REPOSITORY", "repository"),
    ):
        expected = setting(setting_name)
        if expected and data[field] != expected:
            raise Refused("authority mismatch: " + field)
    return data


@contextmanager
def transaction():
    file = path()
    if not file.exists():
        raise Refused("missing fleet state")
    with observed_lock("fleet", aos_seatrec.locked(file)):
        data = read()
        shadow = aos_env.telemetry_mode(Path.cwd()) == "shadow"
        if shadow:
            try:
                import aos_events

                before = aos_events.snapshot(data)
            except Exception:
                shadow = False
        capture = None
        if data.get("activity"):
            try:
                import aos_activity
                import aos_activity_hooks

                if aos_activity.enabled(data):
                    capture = aos_activity_hooks.snapshot(data)
            except Exception:
                print("activity: lifecycle snapshot unavailable", file=sys.stderr)
        channel = aos_env.shadow()
        summary = channel.summary(data) if channel else None
        yield data
        save(file, data, before=summary)
        if capture is not None:
            try:
                aos_activity_hooks.transitions(data, capture)
            except Exception:
                aos_activity.missed(data)
    if shadow:
        aos_events.transitions(data, before)


def header(data):
    return "<!-- aos fleet={fleet} primary={primary} epoch={epoch} schema=1 -->".format(**data)


def validate_board(board, data):
    if board and (
        board["body"].splitlines()[1:2] != [header(data)]
        or len(board.get("_open_boards", [])) > 1
        or [l for l in board["body"].splitlines() if l.startswith("<!-- aos fleet=")] != [header(data)]
    ):
        raise Refused("board authority mismatch or multiple active boards")


def board_lock(root):
    return observed_lock("board", _board_lock(root))


@contextmanager
def _board_lock(root):
    """One writer at a time for the body, the pointer and the merge turn: a
    scheduled tick's heartbeat and a chat turn's plan both read-modify-write
    the same issue body."""
    import time

    with open(root / "board" / "lock", "w") as f:
        import fcntl

        deadline = time.monotonic() + 2
        while not aos_seatrec._try_lock(f.fileno()):
            if time.monotonic() >= deadline:
                raise TimeoutError("board lock busy")
            time.sleep(0.01)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def write_atomic(path: Path, text: str) -> None:
    """Write via a temp file and a rename, so a reader outside the lock (the
    sweep reads the merge turn) never sees a half-written file. The temp
    name is unique: an unlocked writer (the pointer) never races another's."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise

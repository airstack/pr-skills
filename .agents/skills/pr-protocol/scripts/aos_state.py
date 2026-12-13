"""Local fleet authority. Lock the whole operation. Never silently create state on read."""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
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


def save(file, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=file.parent, delete=False, encoding="utf8") as tmp:
        json.dump(data, tmp, sort_keys=True, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, file)


def setting(name, default=""):
    return os.environ.get(name, aos_env.config(Path.cwd()).get(name, default))


def init(repository, alias=None):
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    alias = alias or setting("AOS_MACHINE_ALIAS") or key("m")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", alias) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        raise Refused("invalid repository or public alias")
    with aos_seatrec.locked(file):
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
    with aos_seatrec.locked(file):
        data = read()
        yield data
        save(file, data)


def header(data):
    return "<!-- aos fleet={fleet} primary={primary} epoch={epoch} schema=1 -->".format(**data)


def validate_board(board, data):
    if board and (
        board["body"].splitlines()[1:2] != [header(data)]
        or len(board.get("_open_boards", [])) > 1
        or [l for l in board["body"].splitlines() if l.startswith("<!-- aos fleet=")] != [header(data)]
    ):
        raise Refused("board authority mismatch or multiple active boards")

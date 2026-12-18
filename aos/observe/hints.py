"""Director hints from the local telemetry capabilities file (spec §7)."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import time
from contextlib import suppress
from pathlib import Path

_CAP_FILE = "telemetry-capabilities.json"
_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]{8}$")
_KNOWN_COMMANDS = frozenset(["compare", "live", "problems", "pr", "session", "trace"])
_MAX_AGE = 120
_SKEW_TOLERANCE = 2


def attach(root, data: dict) -> None:
    """Append telemetry hint after scheduling and watch deduplication.

    Modifies data in place. Never raises.
    """
    with suppress(Exception):
        _attach(Path(root), data)


def _attach(root: Path, data: dict) -> None:
    if not _enabled(root):
        return

    from aos.native.accounts import directories

    from .inspection import source as _source

    _, common = directories(str(root))
    aos_dir = Path(common) / "aos"
    uuid = _source(aos_dir)

    cap = _read_cap(aos_dir, uuid)
    freshness = cap["freshness"]

    if freshness == "fresh" and cap["coverage"] != "unavailable":
        nxt = _pick_action(data, cap["commands"], cap["repo"])
    else:
        nxt = ["aos", "events", "status"]

    data["telemetry"] = {
        "coverage": cap["coverage"],
        "freshness": freshness,
        "age_seconds": cap.get("age_seconds"),
        "next": nxt,
    }


def _enabled(root: Path) -> bool:
    with suppress(Exception):
        from aos.core.local_config import primary, settings
        from aos.native.accounts import directories

        _, common = directories(str(root))
        home = primary(Path(common))
        cfg = settings(home, root)
        return cfg.get("AOS_TELEMETRY") == "shadow"
    return False


def _read_cap(aos_dir: Path, uuid: str | None) -> dict:
    cap_path = aos_dir / _CAP_FILE

    try:
        fd = os.open(cap_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
            ):
                return _unavailable_cap()
            raw = f.read(4097)
    except OSError:
        return _unavailable_cap()

    if len(raw) > 4096:
        return _incompatible_cap()

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _incompatible_cap()

    if not isinstance(payload, dict):
        return _incompatible_cap()

    if type(payload.get("schema")) is not int or payload["schema"] != 1:
        return _incompatible_cap()

    for field in ("source", "repo", "as_of", "coverage", "commands"):
        if field not in payload:
            return _incompatible_cap()

    if not isinstance(payload["source"], str):
        return _incompatible_cap()
    if not isinstance(payload["repo"], str) or not _REPO_RE.match(payload["repo"]):
        return _incompatible_cap()
    if type(payload["as_of"]) is not int or payload["as_of"] < 0:
        return _incompatible_cap()
    if not isinstance(payload["coverage"], str):
        return _incompatible_cap()
    if not isinstance(payload["commands"], list):
        return _incompatible_cap()
    if payload["coverage"] not in ("complete", "partial", "unavailable"):
        return _incompatible_cap()

    if not uuid or payload["source"] != uuid:
        return _incompatible_cap()

    commands = [
        c for c in payload["commands"] if isinstance(c, str) and c in _KNOWN_COMMANDS
    ]
    repo = payload["repo"]
    as_of = payload["as_of"]

    if as_of == 0:
        return {
            "freshness": "unavailable",
            "coverage": "unavailable",
            "age_seconds": None,
            "commands": commands,
            "repo": repo,
        }

    now = time.time()
    age = now - as_of

    if age < -_SKEW_TOLERANCE:
        return _incompatible_cap()

    age_seconds = int(max(0.0, age))

    if age_seconds > _MAX_AGE:
        return {
            "freshness": "stale",
            "coverage": payload["coverage"],
            "age_seconds": age_seconds,
            "commands": commands,
            "repo": repo,
        }

    return {
        "freshness": "fresh",
        "coverage": payload["coverage"],
        "age_seconds": age_seconds,
        "commands": commands,
        "repo": repo,
    }


def _unavailable_cap() -> dict:
    return {
        "freshness": "unavailable",
        "coverage": "unavailable",
        "age_seconds": None,
        "commands": [],
        "repo": "",
    }


def _incompatible_cap() -> dict:
    return {
        "freshness": "incompatible",
        "coverage": "unavailable",
        "age_seconds": None,
        "commands": [],
        "repo": "",
    }


def _pick_action(data: dict, commands: list, repo: str) -> list | None:
    """Choose the best telemetry command for this report. Returns None when unsuitable."""
    if not shutil.which("pr-telemetry"):
        return None

    # 1. Single failed trace
    trace_alias = data.get("trace")
    if (
        isinstance(trace_alias, str)
        and _ALIAS_RE.match(trace_alias)
        and "trace" in commands
    ):
        return ["pr-telemetry", "trace", repo, trace_alias]

    # 2. Single PR
    if "pr" in commands:
        pr_num = _single_pr(data)
        if type(pr_num) is int and pr_num > 0:
            return ["pr-telemetry", "pr", repo, str(pr_num)]

    # 3. Fleet problems
    if "problems" in commands:
        return ["pr-telemetry", "problems", repo]

    return None


def _single_pr(data: dict) -> int | None:
    """Return the single PR number if data contains exactly one PR, else None."""
    work = data.get("work", data.get("rows"))
    if isinstance(work, (list, tuple)) and len(work) == 1:
        item = work[0]
        if isinstance(item, dict):
            pr_num = item.get("pr")
            if type(pr_num) is int and pr_num > 0:
                return pr_num

    attention = data.get("attention")
    if isinstance(attention, (list, tuple)) and len(attention) == 1:
        item = attention[0]
        if isinstance(item, dict):
            pr_num = item.get("pr")
            if type(pr_num) is int and pr_num > 0:
                return pr_num

    return None

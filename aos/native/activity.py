"""Private, append-only activity. Unknown outcomes stay unknown."""

import json
import os
import stat
import time

from .accounts import directories

KNOWN = {
    "git": frozenset(
        [
            "add",
            "branch",
            "checkout",
            "cherry-pick",
            "clone",
            "commit",
            "diff",
            "fetch",
            "log",
            "merge",
            "pull",
            "push",
            "rebase",
            "restore",
            "revert",
            "show",
            "status",
            "switch",
            "tag",
            "worktree",
        ]
    ),
    "gh": frozenset(["api", "auth", "issue", "pr", "repo", "run", "workflow"]),
}


def write(root, record):
    try:
        _, common = directories(root)
        directory = os.path.join(common, "aos-scoped-v1")
        try:
            os.mkdir(directory, mode=0o700)
        except FileExistsError:
            pass
        info = os.lstat(directory)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            return
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(os.path.join(directory, "activity.jsonl"), flags, 0o600)
        try:
            info = os.fstat(fd)
            if (
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.getuid()
                and not info.st_mode & 0o077
            ):
                os.write(
                    fd,
                    json.dumps(
                        {**record, "at_ms": time.time_ns() // 1_000_000}
                    ).encode()
                    + b"\n",
                )
        finally:
            os.close(fd)
    except (OSError, ValueError, RuntimeError):
        pass


def _hint(name, *, number=False):
    value = os.getenv(name, "")
    if number:
        return (
            int(value)
            if value.isascii() and value.isdecimal() and len(value) <= 9
            else None
        )
    if (
        0 < len(value) <= 64
        and value.isascii()
        and all(c.isalnum() or c in "._+-" for c in value)
    ):
        return value
    return None


def start(root, tool, args, config):
    operation = args[0] if args and args[0] in KNOWN[tool] else None
    key = os.urandom(16).hex()
    write(
        root,
        {
            "id": key,
            "event": "start",
            "tool": tool,
            "operation": operation,
            "role": _hint("AOS_SKILL"),
            "participant": _hint("AOS_PUBLIC_AGENT"),
            "issue": _hint("AOS_ISSUE", number=True),
            "pr": _hint("AOS_PR", number=True),
            "parent": None,
            "trusted_settings": config is not None,
        },
    )
    return key, time.monotonic_ns()


def finish(root, key, started, code):
    write(
        root,
        {
            "id": key,
            "event": "finish",
            "elapsed_ms": (time.monotonic_ns() - started) // 1_000_000,
            "exit": code if code >= 0 else None,
            "signal": -code if code < 0 else None,
        },
    )

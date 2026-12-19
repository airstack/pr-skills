"""Private trial helper. Copy once to the fresh clone's common Git directory."""

import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MS = 1_000_000
HOLD_NS = 600_000 * MS
START = {"pr", "started_ms", "started_ns"}
COMPLETE = START | {"released_ms", "held_ms"}


def installed_helper():
    common = subprocess.check_output(
        ["git", "rev-parse", "--git-common-dir"], text=True
    ).rstrip("\n")
    helper = Path(__file__)
    if (
        not common
        or helper.is_symlink()
        or helper.resolve(strict=True) != Path(common).resolve() / "review_dispatch.py"
    ):
        raise ValueError("missing setup")
    return helper


def publish(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(record, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def unique_fields(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate field")
    return dict(pairs)


def validate(record, now_ms, now_ns):
    if (
        not isinstance(record, dict)
        or record.keys() not in (START, COMPLETE)
        or any(type(v) is not int or v <= 0 for v in record.values())
        or record["started_ms"] > now_ms
        or record["started_ns"] > now_ns
    ):
        raise ValueError("invalid state")
    if "released_ms" in record and not (
        HOLD_NS <= record["held_ms"] * MS <= now_ns - record["started_ns"]
        and record["started_ms"] + HOLD_NS // MS <= record["released_ms"] <= now_ms
    ):
        raise ValueError("invalid receipt")


def dispatch(helper, pr):
    path = helper.with_suffix(".json")
    selected = None
    while True:
        # Lock the stable script inode, since publication replaces the JSON inode.
        with helper.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.is_symlink():
                raise ValueError("unexpected state link")
            try:
                record = json.loads(path.read_text(), object_pairs_hook=unique_fields)
            except FileNotFoundError:
                if selected is not None:
                    raise
                record = {
                    "pr": pr,
                    "started_ms": time.time_ns() // MS,
                    "started_ns": time.monotonic_ns(),
                }
                publish(path, record)
            now_ns = time.monotonic_ns()
            now_ms = time.time_ns() // MS
            validate(record, now_ms, now_ns)
            start = {k: record[k] for k in START}
            if selected is not None and selected != start:
                raise ValueError("selection changed")
            if record["pr"] != pr or "released_ms" in record:
                return
            selected = start
            elapsed = now_ns - record["started_ns"]
            if elapsed >= HOLD_NS:
                record.update(released_ms=now_ms, held_ms=elapsed // MS)
                validate(record, now_ms, now_ns)
                publish(path, record)
                return
        time.sleep((HOLD_NS - elapsed) / 1_000_000_000)


def main(args):
    try:
        if len(args) != 1 or not re.fullmatch("[1-9][0-9]*", args[0]):
            raise ValueError("expected PR number")
        dispatch(installed_helper(), int(args[0]))
    except (ValueError, OSError, subprocess.CalledProcessError, KeyboardInterrupt):
        print("Review dispatch unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

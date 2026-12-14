"""Optional API 1 reader. Only explicit reporting commands can invoke the companion."""

import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

COMMANDS = {"health", "capabilities", "seat", "execution", "usage", "coverage", "activity", "lineage"}


def query(args, timeout=3):
    if not args or args[0] not in COMMANDS or any(x.startswith("--config") for x in args):
        raise ValueError
    binary = os.environ["AOS_TELEMETRY_BIN"]
    config = os.environ["AOS_TELEMETRY_CONFIG"]
    if not all(Path(p).is_absolute() for p in (binary, config)) or os.getenv("AOS_TELEMETRY_API", "1") != "1":
        raise ValueError
    stop = time.monotonic() + timeout
    with (
        subprocess.Popen(
            [binary, "--config", config, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc,
        selectors.DefaultSelector() as sel,
    ):
        try:
            sel.register(proc.stdout, selectors.EVENT_READ)
            buf = bytearray()
            while sel.select(max(0, stop - time.monotonic())):
                block = os.read(proc.stdout.fileno(), 16384)
                if not block:
                    break
                buf.extend(block)
                if len(buf) > 262144 or time.monotonic() >= stop:
                    raise ValueError
            else:
                raise TimeoutError
            if proc.wait(timeout=max(0, stop - time.monotonic())):
                raise ValueError
        finally:
            if proc.poll() is None:
                proc.kill()
    data = json.loads(buf)
    if data.get("api_version") != 1 or data.get("status") not in {"fresh", "partial", "available"}:
        raise ValueError
    if args[0] == "capabilities" and 1 not in data["api_majors"]:
        raise ValueError
    return data


if __name__ == "__main__":
    if os.getenv("AOS_TELEMETRY") != "shadow":
        print("REFUSED|telemetry disabled")
        sys.exit(1)
    try:
        print(json.dumps(query(sys.argv[1:]), separators=(",", ":"), allow_nan=False))
    except (KeyError, AttributeError, TypeError, ValueError, OSError, subprocess.SubprocessError, RecursionError):
        print("INSTRUMENT|telemetry unavailable")
        sys.exit(2)

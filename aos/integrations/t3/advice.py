"""Recommend the optional MCP connection. Local reads only, and never an error."""
import json
import os
import time

from aos.core import location

from . import settings
from .registration import THREAD_ID

COMMAND = "aos t3 mcp enable"
RECENT = 86400
# aos.host.reach logs this error when T3CLI cannot list threads in time.
TIMEOUT = "refresh failed (T3 list timed out)"
MAX_RECORD = 4096
MAX_FILE = 4 << 20
SUGGESTION = dict(message="T3 MCP is off. It is faster and reads threads in pages", next=COMMAND)
PROBLEM = dict(message="T3 thread list timed out in the last 24 hours and T3 MCP is off", next=COMMAND)


def line(item):
    return f"Suggestion: {item['message']} · next {item['next']}"


def off(root, layers):
    """MCP is off and the user did not choose that with t3.mcp."""
    if layers["runtime"].get("t3", {}).get("mcp") == "off":
        return False
    try:
        return not settings.machine(root)["enabled"]
    except (ValueError, OSError, AttributeError, TypeError):
        return False


def suggestion(root, layers):
    active = os.getenv(THREAD_ID) or layers["project"]["adapters"].get("harness") == "t3"
    return SUGGESTION if active and off(root, layers) else None


def records(path, table):
    """Yield whole records from one private log. Skip any record over the limit."""
    location.check(path, table)
    # The flags also cover a file that is replaced after the check.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as log:
        left, whole = MAX_FILE, True
        while left > 0 and (chunk := log.readline(MAX_RECORD)):
            left -= len(chunk)
            ended = chunk.endswith(b"\n")
            if whole and ended:
                yield chunk
            whole = ended


def timed_out(directory, now=None):
    """Find a thread list timeout in the hourly logs that aos.host.poll writes."""
    now = now or time.time()
    since = now - RECENT
    logs = directory / "logs"
    try:
        table = location.mounts()
        location.check(logs, table, directory=True)
    except (OSError, ValueError):
        return False
    for hour in range(int(now // 3600), int(since // 3600) - 1, -1):
        try:
            for record in records(logs / f"poll-{hour}.jsonl", table):
                try:
                    entry = json.loads(record)
                    if (entry["topic"] == "threads" and entry["error"] == TIMEOUT
                            and since <= entry["at"] <= now):
                        return True
                except (ValueError, KeyError, TypeError, RecursionError):
                    continue
        except (OSError, ValueError):
            continue
    return False

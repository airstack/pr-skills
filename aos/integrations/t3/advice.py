"""Recommend the optional MCP connection. Local reads only, and never an error."""
import json
import os
import time

from . import settings
from .registration import THREAD_ID

COMMAND = "aos t3 mcp enable"
RECENT = 86400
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


def timed_out(directory, now=None):
    """Find a thread list timeout in the hourly logs that aos.host.poll writes."""
    now = now or time.time()
    since = now - RECENT
    for hour in range(int(now // 3600), int(since // 3600) - 1, -1):
        try:
            with (directory / "logs" / f"poll-{hour}.jsonl").open(errors="replace") as log:
                for text in log:
                    if "T3 list timed out" not in text:
                        continue
                    try:
                        entry = json.loads(text)
                        if entry["topic"] == "threads" and since <= entry["at"] <= now:
                            return True
                    except (ValueError, KeyError, TypeError):
                        continue
        except OSError:
            continue
    return False

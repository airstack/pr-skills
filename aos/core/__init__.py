"""Shared identifiers and command failures, usable without the state store."""

import os
lazy import re


def uid():
    return os.urandom(16).hex()


class Failure(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details
        self.exit_code = {
            "STATE_BUSY": 75,
            "BUDGET": 75,
            "STORAGE": 74,
            "STATE_FULL": 74,
            "FENCED": 4,
            "ALREADY_WAITING": 4,
            "SUPERSEDED": 3,
            "CONFLICT": 3,
            "ALREADY_CLAIMED": 3,
            "UNAVAILABLE": 7,
            "UNCERTAIN": 7,
            "REJECTED": 7,
            "UNSUPPORTED": 7,
            "PAUSED": 6,
            "MERGE_LOCKED": 5,
        }.get(code, 2)


def scrub(text):
    """Keep a bounded, printable first line. Never persist headers or bodies."""
    lines = text.splitlines()
    line = lines[0] if lines else ""
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        if value := os.environ.get(key):
            line = line.replace(value, "[redacted]")
    line = re.sub(r"(?i)\b[a-z][\w+.-]*://\S+", "[url]", line)
    line = re.sub(r"(?<!\S)\S+:\S+@[\w.-]+", "[redacted]", line)
    line = re.sub(
        r"(?i)\b(?:authorization|(?:[\w-]*token|password|secret)|bearer|basic)\b"
        r"""[\s"':=]+(?:(?:bearer|basic|token)\s+)?\S+""",
        "[redacted]",
        line,
    )
    line = re.sub(
        r"(?i)(?:gh[pousr]_|github_pat_)[\w-]+|[a-f0-9]{40,}", "[redacted]", line
    )
    return "".join(c if c.isprintable() else " " for c in line)[:240]

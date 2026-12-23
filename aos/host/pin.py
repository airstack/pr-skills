"""Shared JSONC reader and version pin checks. Keep stdlib-only."""

import json
import os
import re
from pathlib import Path

SERIES = re.compile(r"[0-9]+\.[0-9]+")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/', re.S)


class PinError(ValueError):
    """A pin error also stops commands with optional project settings."""

    logging = None

    def __init__(self, message, next=None):
        super().__init__(message)
        self.next = next


def version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise PinError("Invalid aos pin. Expected an exact version such as 0.10.1.")
    return value


def project_pin(value):
    if isinstance(value, str) and SERIES.fullmatch(value):
        return value
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise PinError("Invalid aos pin. Use a series such as 0.10 or a version such as 0.10.1.")
    return value


def release(version):
    return version.split("-fork.")[0]


def series(version):
    return ".".join(version.split(".")[:2])


def home():
    """Match the checkout launcher: an empty variable counts as unset."""
    if value := os.environ.get("AIRSTACK_AOS_HOME"):
        path = Path(value)
    elif base := os.environ.get("HOME"):
        path = Path(base) / ".airstack/aos"
    else:
        raise ValueError("Set AIRSTACK_AOS_HOME or HOME to an absolute path.")
    if not path.is_absolute():
        raise ValueError(
            f"AOS home {path} is not absolute. Set AIRSTACK_AOS_HOME or HOME to an absolute path."
        )
    return path


def compatibility(pin, running):
    if SERIES.fullmatch(pin):
        return "equal" if pin == series(running) else "incompatible"
    if pin == running:
        return "equal"
    width = 2 if pin.startswith("0.") else 1
    if pin.split(".")[:width] == running.split(".")[:width]:
        return "compatible"
    return "incompatible"


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate setting")
    return data


def load(path):
    def strip_comment(match):
        # Keep decoder line numbers aligned with multiline JSONC comments.
        token = match[0]
        return " " + "\n" * token.count("\n") if token.startswith("/") else token

    text = TOKEN.sub(strip_comment, path.read_text())
    try:
        value = json.loads(text, object_pairs_hook=unique)
    except ValueError as error:
        raise ValueError(f"Invalid JSONC in {path}") from error
    if not isinstance(value, dict):
        raise ValueError(f"Expected object in {path}")
    return value

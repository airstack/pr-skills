"""Render public PR signatures from the bound execution, never a thread address."""

import re

import msgspec

from aos.core.api import Refused
from aos.core.local_config import primary, settings
from aos.distribution.release import LOCK


def render(template, skill, actor, seat, run, version=None):
    prefix, _, address = (run.get("route") or "").partition(":")
    runtime = (
        {"t3": "t3", "claude": "native", "codex": "native"}.get(prefix)
        if address
        else None
    )
    fields = {
        "SKILL": skill,
        "RUNTIME": runtime,
        "HARNESS": run.get("harness"),
        "MODEL": run.get("model"),
        "EFFORT": run.get("effort"),
        "AGENT_ID": actor,
        "AGENT_SHORT": actor[:10] if re.fullmatch(r"s-[0-9a-f]{24}", actor) else actor,
        "LANE": seat.get("lane"),
        "VERSION": version,
        "MACHINE": run.get("alias"),
    }

    def expand(match):
        if match[1] not in fields:
            raise Refused("tag.invalid_signature")
        return fields[match[1]] or "-"

    value = re.sub(r"\{([^{}]*)\}", expand, template)
    if any(token in value for token in ("{", "}", "\n", "\r", "\0", "<!--", "-->")):
        raise Refused("tag.invalid_signature")
    return value


def signed(authority, skill, text, *, default=""):
    home = primary(authority.store.directory.parent)
    template = settings(home, home).get("AOS_SIGNATURE", default)
    if not template:
        return text

    def record(key):
        raw = authority.state.read(key)[1]
        return msgspec.json.decode(raw) if raw else {}

    actor = authority.caller.seat
    seat = record("seat/" + actor)
    run = record("execution/" + authority.caller.execution)
    version = None
    if "{VERSION}" in template and (home / LOCK).is_file():
        for line in (home / LOCK).read_text().splitlines():
            if line.startswith("tag "):
                version = line[4:]
                break
    return text + "\n\n" + render(template, skill, actor, seat, run, version)

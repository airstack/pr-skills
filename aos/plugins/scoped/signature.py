"""Render the visible PR signature from local run details."""

import re

from aos.core.api import Refused

DEFAULT_SIGNATURE = "– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}"


def runtime_name(run):
    if not run.get("route") and run.get("runtime") in ("t3", "native"):
        return run["runtime"]
    prefix, _, address = (run.get("route") or "").partition(":")
    return (
        {"t3": "t3", "claude": "native", "codex": "native"}.get(prefix)
        if address
        else None
    )


def render(template, skill, actor, seat, run, version=None):
    fields = {
        "SKILL": skill,
        "RUNTIME": runtime_name(run),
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

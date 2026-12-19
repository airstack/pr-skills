"""Render the public identity from local run details."""

import re

from aos.core.api import Refused

DEFAULT_SIGNATURE = "– From {LABEL}"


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
    short = actor[:10] if re.fullmatch(r"s-[0-9a-f]{24}", actor or "") else actor
    model = run.get("model")
    if model and run.get("modelSource") == "thread":
        model += " (thread setting)"
    effort = run.get("effort")
    detail = f"{model} on {effort}" if model and effort else model or effort
    fields = {
        "LABEL": " | ".join(part for part in (skill, detail, short) if part),
        "SKILL": skill,
        "RUNTIME": runtime_name(run),
        "HARNESS": run.get("harness"),
        "MODEL": model,
        "EFFORT": run.get("effort"),
        "AGENT_ID": actor,
        "AGENT_SHORT": short,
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


def identity(config, person, reference=False):
    """Project a recorded public identity without consulting the current session."""
    from aos.native.attribution import MODEL, _public

    settings = config.get("signatures", {}) if config is not None else None
    selected = (
        settings.get("tagFields", list(MODEL)) if isinstance(settings, dict) else []
    )
    optional = (*MODEL, "machine")
    if not isinstance(selected, list) or any(key not in optional for key in selected):
        selected = []

    def fact(key):
        value = person.get(key)
        return (
            (_public(value) or None)
            if isinstance(value, str) and value != "unknown"
            else None
        )

    result = {"skill": fact("skill"), "agent": fact("agent"), "signature": ""}
    result.update({k: fact(k) if k in selected else None for k in optional})
    result["modelSource"] = (
        "thread" if result["model"] and person.get("modelSource") == "thread" else None
    )
    if not isinstance(settings, dict) or not any(result.values()):
        return result
    template = (
        settings.get("reference", "{LABEL}")
        if reference
        else settings.get("footer", DEFAULT_SIGNATURE)
    )
    if isinstance(template, str) and template:
        try:
            result["signature"] = render(
                template,
                result["skill"],
                result["agent"],
                {},
                dict(result, alias=result["machine"]),
            )
        except Refused:
            import click

            click.echo("Invalid signature template. Footer omitted.", err=True)
    return result


def publisher(config, operation, agent=None):
    """Use only explicitly public hints. Never infer the publisher from an owner."""
    from aos.native.t3 import public_actor

    from .context import actor

    person = actor()
    if not person.get("skill") or person["skill"] == "unknown":
        person["skill"] = operation
    if agent:
        person["agent"] = agent
    if config is not None:
        person = public_actor(person)
    return identity(config, person)


def signed(body, footer):
    return body + "\n\n" + footer if footer else body

"""Render public PR signatures from the bound execution, never a thread address."""

import re
from urllib.parse import quote

import msgspec

from aos.core.api import Refused
from aos.core.local_config import primary, settings
from aos.distribution.release import LOCK

DEFAULT_SIGNATURE = "– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}"
FIELDS = ("runtime", "harness", "model", "effort")
TAG = re.compile(r"<!-- @aos [^<>]*?(?= v=2 [^<>]*-->)")


def _runtime(run):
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
        "RUNTIME": _runtime(run),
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


def _model(run, selected):
    values = {"runtime": _runtime(run), **{k: run.get(k) for k in FIELDS[1:]}}
    return ":".join(
        quote(values[k] or "", safe="") if k in selected else "" for k in FIELDS
    )


def _reader_role(get, seat):
    row = get("seat/" + seat) or {}
    return "security-reader" if row.get("profile") == "security-reader" else "reviewer"


def _implementer(get, pr, review):
    author = review.get("implementer")
    if not author:
        return None
    pinned = get(f"tag/author/{pr}/{review['id']}")
    if pinned:
        return pinned["execution"]
    seat = get("seat/" + author) or {}
    if seat.get("role") == "implementer":
        return seat.get("execution")
    return None


def remember(ctx, pr, action):
    """Pin the plan's author across handoffs and keep past verdicts for signoff."""
    review = ctx.get(f"review/{pr}")
    if review.get("implementer"):
        key = f"tag/author/{pr}/{review['id']}"
        if not ctx.get(key):
            ctx.put(key, {"execution": _implementer(ctx.get, pr, review)})
    if action == "verdict":
        history = f"tag/contributors/{pr}"
        ctx.put(
            history, {**(ctx.get(history) or {}), **contributors(ctx.get, pr, action)}
        )


def contributors(get, pr, action):
    """Map private execution IDs to public roles in stable roster order."""
    if action not in {"round-start", "verdict", "signoff"}:
        return {}
    review = get(f"review/{pr}") or {}
    roster = {}
    for seat in (*review.get("readers", ()), *review.get("cold", ())):
        if action != "round-start" and seat not in review.get("results", {}):
            continue
        execution = review["bindings"][seat]["execution"]
        roster[execution] = _reader_role(get, seat)
    if action != "round-start" and (execution := _implementer(get, pr, review)):
        roster[execution] = "implementer"
    if action == "signoff":
        roster.update(get(f"tag/contributors/{pr}") or {})
    return roster


def _metadata(record, config, run, caller, pr, action):
    selection = config.get("AOS_TAG_MODEL_FIELDS", ",".join(FIELDS))
    if not selection.strip():
        return ""
    selected = {field.strip() for field in selection.split(",")}
    if not selected.issubset(FIELDS):
        raise Refused("tag.invalid_model_fields")
    fields = " model=" + _model(run, selected)
    if config.get("AOS_TAG_CONTRIBUTORS", "yes") == "yes":
        entries = [
            role + ":" + _model(record("execution/" + execution), selected)
            for execution, role in contributors(record, pr, action).items()
            if execution != caller
        ]
        if entries:
            fields += " contributors=" + ",".join(entries)
    return fields


def attributed(authority, skill, text, pr, action):
    """Add independently configurable public metadata and a visible footer."""
    home = primary(authority.store.directory.parent)
    try:
        config = settings(home, home, public_tags=True)
    except ValueError as exc:
        raise Refused("tag.invalid_config") from exc
    template = config.get("AOS_SIGNATURE", DEFAULT_SIGNATURE)

    def record(key):
        raw = authority.state.read(key)[1]
        return msgspec.json.decode(raw) if raw else {}

    actor = authority.caller.seat
    execution = authority.caller.execution
    run = record("execution/" + execution)
    metadata = _metadata(record, config, run, execution, pr, action)
    if metadata:
        text = TAG.sub(lambda match: match[0] + metadata, text, count=1)
    if not template:
        return text
    seat = record("seat/" + actor)
    version = None
    if "{VERSION}" in template and (home / LOCK).is_file():
        for line in (home / LOCK).read_text().splitlines():
            if line.startswith("tag "):
                version = line[4:]
                break
    return text + "\n\n" + render(template, skill, actor, seat, run, version)

"""Render public PR signatures from the bound execution, never a thread address."""

import re
from urllib.parse import quote

import msgspec

from aos.core import catalog, layout
from aos.core.api import Refused
from aos.core.local_config import primary
from aos.native.accounts import trusted
from aos.plugins.scoped.signature import DEFAULT_SIGNATURE, render, runtime_name

FIELDS = ("runtime", "harness", "model", "effort")
TAG = re.compile(r"<!-- @aos [^<>]*?(?= v=2 [^<>]*-->)")


def _model(run, selected):
    values = {"runtime": runtime_name(run), **{k: run.get(k) for k in FIELDS[1:]}}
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
    selected.discard("machine")  # Managed markers have no public machine slot.
    if not selected:
        return ""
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
    try:
        home = primary(authority.store.directory.parent)
        policy = trusted(home, with_directory=True)
        if policy is None:
            return text
        directory, shared = policy
        config = catalog.settings(catalog.effective(shared, {}, {}))
    except (ValueError, OSError):
        # Missing or invalid trusted policy cannot authorize any disclosure.
        return text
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
    if "{VERSION}" in template:
        try:
            lock = layout.bounded(home / directory / "config/pr-skills.lock", 65536)
            for line in (lock or "").splitlines():
                if re.fullmatch(r"tag v[0-9][a-zA-Z0-9.+-]{0,63}", line):
                    version = line[4:]
                    break
        except (OSError, ValueError):
            pass
    selected = config.get("AOS_TAG_MODEL_FIELDS", ",".join(FIELDS)).split(",")
    display = {field: run.get(field) for field in FIELDS if field in selected}
    if "runtime" in selected:
        display["runtime"] = runtime_name(run)
    return text + "\n\n" + render(template, skill, actor, seat, display, version)

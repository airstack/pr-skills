"""Collapse untrusted harness JSON to a route digest, event name and optional count."""

import sys
from dataclasses import replace
from typing import get_args

import click
import msgspec

from aos.core.api import Caller
from aos.core.context import emit
from aos.core.registry import digest

from ...contracts import Observation
from ...policy import limits, read, role_key


def handle(workspace, harness, event, raw):
    if not raw or len(raw) > 65536 or not (workspace.root / "state.sqlite").exists():
        return
    data = msgspec.json.decode(raw, type=dict)
    if data.get("agent_id") or data.get("stop_hook_active"):
        return
    name = data.get("hook_event_name", event)
    if (event and name != event) or name not in get_args(
        Observation.__annotations__["event"]
    ):
        return
    if harness == "codex" and name == "Stop":
        return
    session = data.get("session_id")
    if (
        not isinstance(session, str)
        or not 0 < len(session) <= 500
        or any(c.isspace() for c in session)
    ):
        return
    address = digest(f"{harness}:{session}")
    with workspace.authority(readonly=True) as reader:

        def load(key):
            record = reader.state.read(key)[1]
            return msgspec.json.decode(record) if record else {}

        route = load("route/" + address)
        if not route.get("active"):
            return
        actor = Caller(route["seat"], route["execution"])
        if workspace.receiver and workspace.receiver != actor:
            return
        seat = load("seat/" + actor.seat)
        if seat.get("role") == "reviewer":
            return
        selected = limits(read(workspace.root, "config.json"), role_key(seat["role"]))
    count = data.get("context_tokens")
    if type(count) is not int or count <= 0:
        count = None
    with replace(workspace, caller=actor).authority() as authority:
        result = authority.provider_call(
            "runtime.observe",
            {
                "harness": harness,
                "event": name,
                "session": address,
                "tokens": count,
                "limits": selected,
            },
        )
    notice = result.data.get("notice")
    if notice == "recover":
        text = "Read the seat handoff and check current controls before resuming."
    elif notice in ("compact", "maximum"):
        text = "Save the seat handoff and compact at the next safe point."
    else:
        return
    if name == "PostCompact":
        emit({"systemMessage": text})
    else:
        emit({"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}})


@click.command()
@click.argument("harness", type=click.Choice(["claude", "codex"]))
@click.argument("event", required=False)
@click.pass_obj
def observe(workspace, harness, event):
    """Observe a bound session from stdin. Ignore unknown sessions and malformed events.

    Example
      aos --repo-root . hook observe codex PreCompact
    """
    try:
        handle(workspace, harness, event, sys.stdin.buffer.read(65537))
    except Exception:  # noqa: BLE001 - hooks must fail open
        # Never allow instrumentation failures or private input to reach the harness.
        return

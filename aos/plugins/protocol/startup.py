"""Compose admission and startup using the existing single-seat authority."""

import os
from dataclasses import replace
from uuid import uuid4

import click

from aos.core.api import Caller, Refused
from aos.core.context import deliver
from aos.core.registry import digest
from aos.plugins.board.github import GitHub
from aos.plugins.runtime.inspection import readiness
from aos.plugins.scheduler.github import synchronize

from . import assigned_role


def start(workspace, role, checkout, preview):
    """Resolve an assigned T3 route. Only an unassigned root can create a seat."""
    thread = os.environ.get("T3CODE_THREAD_ID")
    route = f"t3:{thread}" if thread else None
    if not workspace.managed or (not route and not workspace.receiver):
        raise click.UsageError(
            "Automatic binding needs a T3 thread. Otherwise have the operator or supervisor bind your route and set AOS_SEAT and AOS_EXECUTION."
        )
    with workspace.authority(readonly=True) as auth, auth.snapshot() as view:
        caller = workspace.receiver
        if route:
            claim = view.get("route/" + digest(route))
            if claim and not claim["active"]:
                raise click.ClickException(
                    "This thread was retired. Ask the supervisor for a new receiver."
                )
            assigned = Caller(claim["seat"], claim["execution"]) if claim else None
            if caller and caller != assigned:
                raise click.ClickException(
                    "This thread does not match the supplied seat. Check your binding."
                )
            caller = assigned
        if caller:
            seat = view.get("seat/" + caller.seat)
            if not seat or assigned_role(seat) != role:
                raise click.ClickException(
                    "Role mismatch. Read the assigned role skill or ask the supervisor to reconcile the binding."
                )
        elif role not in ("director", "queue"):
            raise click.ClickException(
                "No assignment for this thread. Ask the supervisor to bind this receiver before retrying."
            )
    info = {"action": "resume" if caller else "start"}
    if role in ("director", "queue"):
        report = readiness(workspace, checkout, (), None)
        info["setup"] = {
            "ready": report["ready"],
            "errors": report["errors"],
            "roles": len(report["roles"]),
            "watch": report.get("watch"),
        }
    if caller is None:
        with workspace.authority(readonly=True) as auth:
            admission = auth.call("scheduler.admit", {"kind": role})
        if admission.exit_code:
            deliver(admission)
        if admission.data["action"] != "start":
            raise click.ClickException(
                "Another root already owns this fleet. Inspect aos --operator seat inventory and resume the original thread."
            )
        if preview:
            return workspace, {**info, "action": "would bind"}
        caller = Caller(role + "-" + uuid4().hex[:12], "e-" + uuid4().hex)
        native = {}
        for harness, key in (
            ("codex", "CODEX_THREAD_ID"),
            ("claude", "CLAUDE_CODE_SESSION_ID"),
        ):
            if session := os.getenv(key):
                native = {"harness": harness, "native": session}
                break
        with workspace.authority() as auth:
            result = auth.call(
                "seat.bind",
                {
                    "seat": caller.seat,
                    "execution": caller.execution,
                    "identity": caller.seat,
                    "role": role,
                    "route": route,
                    "routing_verified": True,
                    **native,
                },
            )
        if result.exit_code:
            deliver(result)
    info["binding"] = f"export AOS_SEAT={caller.seat} AOS_EXECUTION={caller.execution}"
    return replace(workspace, caller=caller), info


def refresh(workspace, info):
    """A failed forge read cannot undo binding or hide the recovery instructions."""
    try:
        repo = workspace.repository
        workspace.verify_repository(repo)
        with workspace.authority() as auth:
            synced = synchronize(auth, GitHub(repo))
        info["sync"] = synced.code
        if synced.exit_code or synced.data.get("incomplete"):
            info["retry"] = f"aos fleet sync --repo {repo}"
        with workspace.authority(readonly=True) as auth:
            status = auth.call("project.status", {})
        if not status.exit_code:
            info["fleet"] = status.data
    except (OSError, Refused, ValueError):
        info["sync"] = "unavailable"
        info["retry"] = f"aos fleet sync --repo {workspace.repository}"

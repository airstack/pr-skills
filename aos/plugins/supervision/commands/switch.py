"""Inspect state directly, then probe the watcher without arming or starting it."""

import sqlite3

import click

from aos.core.api import Refused
from aos.core.context import emit
from aos.core.watcher import client
from aos.core.watcher.config import settings


def report(health, status, *, managed, enabled):
    alerts = []
    hints = []
    running = status.get("state") == "running"
    active = enabled and not health["manual"]
    if not active:
        hints.append("Manual mode. Check the board, inbox and assigned PRs directly.")
    elif health["operator_due"]:
        alerts.append("overdue-root")
        hints.append(
            "Check the listed scopes and supervisor receivers. Reconcile before replacing a seat."
        )
    if active and health["operator_stalls"]:
        alerts.append("stalled-root")
        hints.append(
            "Inspect stalled assignments, decisions and effects. Confirm the seat is still runnable before intervention."
        )
    if active and (health["roots"] or health["pending"] or health["generation"]):
        if not running:
            alerts.append("watcher-unavailable")
            hints.append(
                "Check sources manually. Run aos service watcher status, then aos service watcher start if stopped."
            )
        elif managed and status.get("generation") != health["generation"]:
            alerts.append("generation-mismatch")
            hints.append(
                "Recheck watcher status and the enrolled checkout before rearming."
            )
        elif managed:
            sources = status.get("sources") or {}
            failed = sorted(
                k
                for k in (
                    "board",
                    "decisions",
                    "pulls",
                    "supervision",
                    "landing",
                    "retention",
                )
                if (sources.get(k) or {}).get("state") not in ("ok", "starting")
            )
            if failed:
                alerts.extend("source-" + k for k in failed)
                hints.append(
                    "Check the affected sources directly. Inspect aos service watcher status before relying on waits."
                )
    return {
        "state": "alert" if alerts else "manual" if not active else "ok",
        "watcher": status.get("state", "unavailable"),
        "alerts": alerts,
        "next": hints,
        **health,
    }


@click.command()
@click.pass_obj
def switch(workspace):
    """Check overdue work independently without starting or stopping the watcher.

    Run as the operator or a bound director or queue root. Exit 1 on an
    alert, 2 on an unreadable snapshot. This never acknowledges work.

    Example
      aos --repo-root . --operator watch overdue
    """
    try:
        if not (workspace.root / "state.sqlite").is_file():
            raise Refused("fleet.unavailable")
        with workspace.authority(readonly=True) as authority:
            result = authority.call("supervision.health", {})
            if result.exit_code:
                raise Refused(result.code)
        enabled = not workspace.managed or settings(workspace.root).enabled
    except (Refused, ValueError, OSError, sqlite3.Error) as exc:
        emit(
            {
                "state": "unavailable",
                "code": str(exc) if isinstance(exc, Refused) else "inspection_failed",
                "next": [
                    "Check enrollment, binding and watcher configuration. Inspect sources manually."
                ],
            }
        )
        raise click.exceptions.Exit(2) from exc
    try:
        status = client.status(workspace.root, io_limit=0.5)
    except (OSError, ValueError):
        status = {"state": "unreachable"}
    snapshot = report(result.data, status, managed=workspace.managed, enabled=enabled)
    emit(snapshot)
    if snapshot["alerts"]:
        raise click.exceptions.Exit(1)

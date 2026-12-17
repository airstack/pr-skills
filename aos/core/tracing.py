"""Causality for one process. Context never participates in authorization."""

from contextvars import ContextVar
from functools import wraps
from time import monotonic_ns, time_ns
from uuid import uuid4

import click
import msgspec

from .api import Cause, Refused
from .history import NIL, History

cause = ContextVar("aos_cause", default=None)


def attach(group, prefix=()):
    """Name commands from their registered paths. Never retain argv, input or output."""
    for name, command in group.commands.items():
        path = (*prefix, name)
        if path[0] in {
            "events",
            "telemetry",
            "switch",
            "activity",
            "schema",
            "setup",
            "migration",
            "skills",
            "report",
            "session",
            "runtime",
            "read-files",
        }:
            continue
        if isinstance(command, click.Group):
            attach(command, path)
        else:
            command.callback = instrument(command.callback, ".".join(path))


def instrument(callback, name):
    @wraps(callback)
    def invoke(*args, **kwargs):
        ctx = click.get_current_context()
        workspace = ctx.obj
        if not getattr(workspace, "history", False):
            return callback(*args, **kwargs)
        root = uuid4()
        token = cause.set(Cause(root, root, 1))
        start = monotonic_ns()
        stamp = time_ns() // 1_000_000
        status = 2
        try:
            value = callback(*args, **kwargs)
            status = 0
            return value
        except Refused:
            status = 1
            raise
        except (click.ClickException, click.exceptions.Exit) as exc:
            status = exc.exit_code
            raise
        finally:
            cause.reset(token)
            record(
                workspace,
                str(root),
                getattr(ctx.command, "aos_history_name", name),
                stamp,
                status,
                (monotonic_ns() - start) // 1000,
            )

    return invoke


def arming(workspace):
    """An exec replaces the instrumented process before its finally block."""
    parent = cause.get()
    if parent:
        record(workspace, str(parent.root), "watch", time_ns() // 1_000_000, None, 0)


def record(workspace, root, name, stamp, status, elapsed, *, scope="fleet"):
    # Never create a workspace or change a command's outcome for diagnostics.
    if not workspace.root.is_dir():
        return
    import sqlite3
    from contextlib import closing

    fleet, epoch, producer = NIL, 0, NIL
    try:
        path = workspace.root / "state.sqlite"
        if path.is_file():
            with closing(
                sqlite3.connect(
                    path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0
                )
            ) as db:
                fleet, epoch, producer = db.execute(
                    "SELECT fleet,epoch,producer FROM authority"
                ).fetchone()
        common = {
            "aos": 1,
            "v": 1,
            "root": root,
            "fleet": fleet,
            "epoch": epoch,
            "producer": producer,
            "actor": msgspec.to_builtins(workspace.caller),
            "scope": scope,
        }
        History(workspace.root / "events.sqlite").append(
            [
                dict(
                    common,
                    id=root,
                    depth=0,
                    parent=None,
                    type="cli.invoked",
                    at_ms=stamp,
                    data={"op": name},
                ),
                dict(
                    common,
                    id=str(uuid4()),
                    depth=1,
                    parent=root,
                    type="cli.completed" if status is not None else "watch.requested",
                    at_ms=time_ns() // 1_000_000,
                    data={"op": name, "code": status, "elapsed_us": elapsed}
                    if status is not None
                    else {"op": name},
                ),
            ]
        )
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return

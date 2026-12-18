"""Stopped-fleet operator boundary. Derive all writable paths from the primary checkout."""

import json
import os
import sqlite3
from contextlib import contextmanager

from aos.core.api import Refused
from aos.core.local_config import primary
from aos.core.preflight import migration_source

from .fence import Fence
from .promotion import promote, validate
from .snapshot import load, require, unique


@contextmanager
def checked():
    """Avoid printing raw private plan values or contents of unreadable stores."""
    try:
        yield
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OverflowError,
        OSError,
        sqlite3.Error,
    ) as exc:
        raise Refused("migration.invalid_or_unavailable_evidence") from exc


def plan(stream):
    require(not stream.isatty(), "plan_stdin_required")
    raw = stream.read(65537)
    require(0 < len(raw) <= 65536, "plan_size")
    return json.loads(raw, object_pairs_hook=unique)


def target(workspace, checkout, backup, expect, receivers_stopped, confirm_cutover):
    require(
        workspace.managed and not workspace.receiver and checkout is not None,
        "operator_required",
    )
    require(
        not any(os.getenv(key) for key in ("AOS_AGENT", "AOS_SEAT", "AOS_EXECUTION")),
        "unbound_operator_required",
    )
    require(receivers_stopped is True, "receivers_running")
    require(confirm_cutover is True, "confirmation_required")
    common = workspace.root.parent
    home = primary(common)
    require(home == checkout.resolve(), "primary_required")
    source = migration_source(common)
    backup = backup.absolute()
    require(
        backup.resolve() == backup
        and not backup.is_relative_to(home)
        and not backup.is_relative_to(common),
        "invalid_backup",
    )
    registry = workspace.registry(None)
    require(registry.writer.startswith("aos.1-"), "installed_runtime_required")
    fence = Fence(
        source,
        backup,
        workspace.root,
        expect,
        registry.writer.removeprefix("aos.1-"),
        common=common,
    )
    fence.check()
    return fence


def prepare(fence):
    from . import inspect

    result = inspect(fence.backup)
    require(not result["blockers"], "unresolved_work")
    validate(fence, load(fence.backup))
    fence.prepare(receivers_stopped=True)
    return {
        "phase": "staged",
        "archived": result["archived"],
        "digest": fence.digest,
        "recheck_queued": result["recheck_queued"],
    }


def activate(workspace, checkout, fence, repo, node, stream, recheck_queued):
    receivers = plan(stream)
    meta = promote(
        fence,
        checkout=checkout,
        repository=repo,
        node=node,
        lookup=workspace.lookup,
        successors=receivers,
        recheck_queued=recheck_queued,
    )
    return {
        "phase": "paused",
        "fleet": meta["fleet"],
        "digest": fence.digest,
        "replaced": len(receivers),
    }

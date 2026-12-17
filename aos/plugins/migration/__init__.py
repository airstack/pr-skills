"""Rehearse a conversion in private staging. Never mutate or activate the source."""

import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from aos.core.api import Refused

from .restore import restore
from .snapshot import fingerprint, load, report, require


def rehearse(source, destination=None, expected=None, *, recheck_queued=False):
    result = {
        "converted": False,
        "blockers": [],
        "activation_blockers": ["offline_rehearsal_only"],
    }
    try:
        snapshot = load(source)
        result = report(snapshot)
        if destination is not None:
            require(expected == snapshot.digest, "snapshot_changed")
            require(
                not destination.exists() and not destination.is_symlink(),
                "existing_destination",
            )
            require(
                not destination.resolve().is_relative_to(source.resolve()), "in_place"
            )
        if result["recheck_queued"] and destination is not None:
            require(recheck_queued is True, "recheck_ack_required")
        if result["blockers"]:
            return result
        parent = None
        if destination is not None:
            parent = destination.parent
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=parent) as temp:
            directory = Path(temp) / "detached"
            result["wakes"] = restore(snapshot, directory)
            require(snapshot.digest == fingerprint(source), "snapshot_changed")
            if destination is not None:
                # Publish a single closed, private SQLite file under a new name.
                destination.mkdir(mode=0o700)
                try:
                    os.replace(directory / "state.sqlite", destination / "state.sqlite")
                except OSError:
                    destination.rmdir()
                    raise
                result["converted"] = True
    except Refused as exc:
        result["blockers"].append(str(exc))
    except (
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        OverflowError,
        OSError,
        sqlite3.Error,
    ):
        result["blockers"].append("migration.invalid_or_unreadable_snapshot")
    return result


def inspect(source):
    return rehearse(source)


def convert(source, destination, expected, *, recheck_queued=False):
    return rehearse(source, destination, expected, recheck_queued=recheck_queued)

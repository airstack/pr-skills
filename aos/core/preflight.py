"""Locate previous installations before creating a new writer authority."""

import os
import re
import subprocess
from pathlib import Path

from .api import Refused
from .local_config import primary as primary_checkout

DEFAULT = ".aos-pr-skills/state"
CONFIG = ".aos-pr-skills/config"


def previous_stores(common, *, migration=False):
    """Check every checkout, even if an override currently hides its state."""
    primary = primary_checkout(common)
    try:
        rows = subprocess.check_output(
            ["git", "--git-dir", str(common), "worktree", "list", "--porcelain", "-z"],
            timeout=5,
            stderr=subprocess.DEVNULL,
        ).split(b"\0")
    except subprocess.SubprocessError as exc:
        raise Refused("fleet.checkout_inventory_required") from exc
    roots = {primary} | {
        Path(os.fsdecode(row[9:])) for row in rows if row.startswith(b"worktree ")
    }
    shared = primary / CONFIG / "pr-skills.env"
    local = primary / CONFIG / "pr-skills.local.env"
    configs = {
        base / CONFIG / name
        for base in roots
        for name in ("pr-skills.env", "pr-skills.local.env")
    }
    named = os.environ.get("AOS_PR_SKILLS_ENV")
    if named:
        configs.add(Path(named).expanduser())
    declared = {}
    for path in configs:
        if migration and (path.is_symlink() or path.resolve() != path):
            raise Refused("migration.ambiguous_store")
        if path.is_file():
            raw = (
                path.read_bytes().decode("utf-8")
                if migration
                else path.read_text(encoding="utf-8")
            )
            values = re.findall(r'^AOS_DIR="([^"\r\n]*)"$', raw, re.MULTILINE)
            # The released shell and Python readers disagree on duplicates,
            # CRLF and empty local overrides. Never guess which writer ran.
            if migration and (
                len(values) > 1
                or len(re.findall(r"^AOS_DIR=", raw, re.MULTILINE)) != len(values)
                or values == [""]
            ):
                raise Refused("migration.ambiguous_store")
            if values:
                declared[path] = values
    values = {v for group in declared.values() for v in group if v}
    # AOS_DIR now selects the installation. Only legacy files describe state.
    if (
        migration
        and local not in declared
        and shared not in declared
        and (common / "aos-install/config-transition").is_file()
        and has_store(primary / ".aos")
    ):
        values.add(".aos")
        declared[local] = [".aos"]
    if not migration:
        # Even an unconfigured older store must block fresh enrollment.
        values.update((DEFAULT, ".aos"))
    elif local not in declared:
        if named and Path(named).expanduser() not in declared:
            values.add(DEFAULT)
        # A checkout without a shared file inherits the primary file. A
        # checkout with its own file but no setting uses the old default.
        for root in roots:
            own = root / CONFIG / "pr-skills.env"
            if (own if own.is_file() else shared) not in declared:
                values.add(DEFAULT)
    if migration:
        # Only the two supported primary-local paths are writable. An
        # implicit default is not an alternate writer when it has no data.
        for name in (DEFAULT, ".aos"):
            directory = primary / name
            if directory.resolve() != directory or directory.is_symlink():
                raise Refused("migration.ambiguous_store")
            if has_store(directory):
                values.add(name)
        if any(
            value
            not in {DEFAULT, ".aos", str(primary / DEFAULT), str(primary / ".aos")}
            for value in values
        ):
            raise Refused("migration.ambiguous_store")
    return {primary / Path(value).expanduser() for value in values}


def has_store(directory):
    for filename in (
        "fleet.json",
        "inbox.sqlite3",
        "inbox.sqlite3-wal",
        "inbox.sqlite3-shm",
        "inbox.sqlite3-journal",
    ):
        try:
            (directory / filename).lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def migration_source(common):
    stores = previous_stores(common, migration=True)
    if len(stores) != 1:
        raise Refused("migration.ambiguous_store")
    return stores.pop()


def require_empty(common):
    if any(has_store(directory) for directory in previous_stores(common)):
        raise Refused("fleet.migration_required")

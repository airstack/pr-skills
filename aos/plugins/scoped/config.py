"""Read-only configuration inspection. Never run candidate hooks."""

import os
from pathlib import Path

import click

from aos.core import catalog, layout, local_config
from aos.native import accounts

from . import policy
from .runtime import action, checkout

SHARED = "config.jsonc"
LOCAL = "config.local.jsonc"


def _read(root, local=False):
    name = LOCAL if local else SHARED
    try:
        if not local and not (Path(layout.config(root)) / name).is_file():
            raise ValueError("missing required configuration")
        data = local_config.read_config(root, local=local)
        catalog.validate(data, local=local)
        if not local:
            policy.settings(data)
        return data
    except (OSError, UnicodeError, RecursionError):
        raise click.ClickException(f"{name} cannot be read") from None
    except ValueError as exc:
        raise click.ClickException(f"{name} — {exc}") from None


def _layers(candidate):
    root = checkout()
    try:
        _, common = accounts.directories(root)
        primary = local_config.primary(Path(common))
        if candidate:
            shared = _read(root)
        else:
            trusted = accounts.trusted(root, with_directory=True)
            if trusted is None:
                raise ValueError(
                    "Trusted policy unavailable. Use aos config validate for candidate files."
                )
            directory, shared = trusted
            if directory != layout.directory(primary):
                raise ValueError("Trusted directory differs from primary checkout.")
            policy.settings(shared)
            # The native observations path uses the primary checkout for
            # telemetry preferences, even before a policy commit is pushed.
            primary_config = local_config.read_config(primary)
            shared = dict(shared)
            shared["telemetry"] = primary_config.get("telemetry", {})
        local = _read(primary, True)
        resolved = catalog.effective(shared, local, {} if candidate else os.environ)
        return shared, local, resolved
    except OSError:
        raise click.ClickException("Cannot resolve checkout configuration.") from None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None


def _ignored():
    retired = (set(catalog.LEGACY) | catalog.MANAGED) - {
        "AOS_HISTORY",
        "AOS_REPORTS_DIR",
    }
    return sorted(
        (retired | set(catalog.NAMES)).intersection(os.environ) - set(catalog.OVERRIDES)
    )


def _value(path, data):
    value = catalog.get(data, path)
    if value is not None and "P" in catalog.FIELDS[path][2]:
        return "[redacted]"
    return value


def _describe(path):
    kind, default, layers, reader = catalog.FIELDS[path]
    allowed = [
        name for letter, name in (("S", SHARED), ("L", LOCAL)) if letter in layers
    ]
    if "E" in layers:
        allowed.append(next(k for k, v in catalog.OVERRIDES.items() if v == path))
    return {
        "type": {
            list: "array",
            dict: "object",
            str: "string",
            int: "integer",
            bool: "boolean",
        }[kind],
        "default": default,
        "allowed": allowed,
        "private": "P" in layers,
        "reader": reader,
    }


@action("config.defaults", write=False, existing_store=True)
def defaults():
    """List defaults, field types and allowed overrides."""
    return {"fields": {p: _describe(p) for p in catalog.FIELDS}}


@action("config.validate", write=False, existing_store=True)
def validate():
    """Validate checkout policy and primary local settings without process overrides."""
    from .board_templates import validate_templates

    shared, _, _ = _layers(True)
    validate_templates(checkout(), shared)
    return {"candidate": "valid", "ignored_environment": _ignored()}


@action("config.show", write=False, existing_store=True)
def show():
    """Show effective settings with private fields redacted."""
    _, _, data = _layers(False)
    return {
        "settings": {
            p: _value(p, data)
            for p in catalog.FIELDS
            if catalog.get(data, p) is not None
        },
        "ignored_environment": _ignored(),
    }


def _lookup(path, details):
    if path not in catalog.FIELDS:
        raise click.UsageError("Unknown field. See aos config defaults.")
    shared, local, data = _layers(False)
    result = {"path": path, "value": _value(path, data)}
    if details:
        result.update(_describe(path))
        layers = []
        if catalog.FIELDS[path][1] is not None:
            layers.append("default")
        if catalog.get(shared, path) is not None:
            layers.append(SHARED)
        if catalog.get(local, path) is not None:
            layers.append(LOCAL)
        layers.extend(
            k for k, v in catalog.OVERRIDES.items() if v == path and k in os.environ
        )
        result.update(
            source=layers[-1] if layers else "unset",
            layers=layers,
            ignored_environment=_ignored(),
        )
    return result


@action("config.get", write=False, existing_store=True)
@click.argument("path")
def get(path):
    """Read one dotted configuration field."""
    return _lookup(path, False)


@action("config.explain", write=False, existing_store=True)
@click.argument("path")
def explain(path):
    """Show field provenance and permitted overrides."""
    return _lookup(path, True)


ACTIONS = (show, get, explain, defaults, validate)

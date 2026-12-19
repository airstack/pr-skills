"""Offline readiness evidence. Never discover providers, enroll a host or create state."""

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import get_args

import msgspec

from aos.core import enrollment, layout
from aos.core.api import Refused
from aos.core.local_config import primary, settings
from aos.core.watcher.config import settings as watch_settings

from .contracts import Role
from .models import select_routes
from .policy import compile_policy, read, role_key


def markers(env):
    forced = env.get("AOS_RUNTIME")
    if forced:
        harness = (
            forced
            if forced in {"claude", "codex", "grok", "antigravity"}
            else "unknown"
        )
    elif env.get("CODEX_THREAD_ID") or env.get("CODEX_SESSION_ID"):
        harness = "codex"
    elif env.get("CLAUDECODE") or env.get("CLAUDE_CODE_SESSION_ID"):
        harness = "claude"
    else:
        harness = "unknown"
    mode = env.get("AOS_T3")
    t3 = mode == "1" if mode in {"0", "1"} else bool(env.get("T3CODE_THREAD_ID"))
    return {"harness": harness, "t3": t3}


def _checked(path, limit=1_048_576):
    if not path.is_file() or path.resolve() != path or path.stat().st_size > limit:
        raise ValueError
    return path.read_bytes()


def check_package(checkout, writer):
    base = checkout.resolve() / layout.directory(checkout)
    lock = _checked(base / "runtime.lock")
    pin = sha256(lock).hexdigest()
    if (
        _checked(base / "runtime.sha256", 66) != (pin + "\n").encode()
        or writer != "aos.1-" + pin
    ):
        return "runtime.pin_mismatch"
    metadata = msgspec.json.decode(lock, type=dict)
    if metadata.get("format") != 1 or not isinstance(metadata.get("files"), dict):
        return "runtime.invalid_lock"
    for name in (
        "aos",
        "pr-telemetry-fleet.py",
        "runtime/aos/plugins.json",
        "runtime/uv.lock",
    ):
        if sha256(_checked(base / name, 4_194_304)).hexdigest() != metadata[
            "files"
        ].get(name):
            return "runtime.file_mismatch"
    if not os.access(base / "aos", os.X_OK):
        return "runtime.not_executable"
    return "ok"


def capabilities(workspace, checkout):
    info = {
        **markers(os.environ),
        "mode": "installed" if workspace.managed else "offline",
        "commands": {},
        "services": [],
        "checks": {},
        "provider_access": "unknown",
    }
    checks = info["checks"]
    try:
        path = workspace.root / "plugins.json"
        registry = workspace.registry(_checked(path) if path.exists() else None)
        info["commands"] = {
            name: name in registry.operations
            for name in ("runtime.pick", "runtime.observe", "seat.bind", "watch.ack")
        }
        info["services"] = sorted(registry.config.services)
        checks["registry"] = (
            "ok" if all(info["commands"].values()) else "runtime.missing_operations"
        )
    except (OSError, ValueError, TypeError):
        checks["registry"] = "runtime.invalid_registry"
        return info
    if workspace.managed:
        try:
            checks["package"] = check_package(
                checkout or primary(workspace.root.parent), registry.writer
            )
        except (OSError, ValueError, RuntimeError):
            checks["package"] = "runtime.invalid_package"
        for category, probe in (
            ("host", enrollment.host),
            ("fleet", lambda: enrollment.inspect(workspace.root, registry.pin)),
        ):
            try:
                probe()
                checks[category] = "ok"
            except Refused as exc:
                checks[category] = str(exc)
            except (OSError, sqlite3.Error, ValueError):
                checks[category] = "runtime.unreadable"
    return info


def _age(machine, days):
    raw = machine.get("discoveredAt")
    if not raw:
        return "unknown"
    try:
        delta = datetime.now(UTC) - datetime.fromisoformat(raw)
        duration = timedelta(days=float(days))
        if delta < timedelta(minutes=-5) or duration < timedelta():
            return "invalid"
        return "stale" if delta > duration else "current"
    except (ValueError, OverflowError, TypeError):
        return "invalid"


def readiness(workspace, checkout, roles, harness):
    report = capabilities(workspace, checkout)
    errors = [value for value in report["checks"].values() if value != "ok"]
    report.update(errors=errors, inventory="unknown", roles=[], source=harness or "t3")
    if workspace.managed:
        try:
            watch = watch_settings(workspace.root)
            report["watch"] = {"enabled": watch.enabled, "timeout": watch.timeout}
        except (OSError, ValueError):
            report["watch"] = None
    try:
        days = 14
        if workspace.managed:
            home = primary(workspace.root.parent)
            days = settings(home, checkout or home).get("AOS_MACHINE_STALE_DAYS", 14)
        policy = read(workspace.root, "config.jsonc")
        machine = read(workspace.root, "config.local.jsonc")
        report["inventory"] = _age(machine, days)
        for name in dict.fromkeys(roles or get_args(Role)):
            try:
                role = compile_policy(policy, machine, name, harness)
                notes = list(role.notes)
                selected, gaps = select_routes(
                    role, list(role.models), role.effort, notes
                )
                report["roles"].append(
                    {
                        "role": role.role,
                        "choices": len(selected),
                        "missing": len(gaps),
                        "notes": sorted(set(notes)),
                    }
                )
                if gaps or not selected:
                    errors.append(f"{role.role}.route_missing")
            except Refused as exc:
                errors.append(str(exc))
                if str(exc) not in {"runtime.invalid_role", "runtime.ambiguous_reader"}:
                    report.setdefault("failed_roles", {})[role_key(name)] = str(exc)
    except Refused as exc:
        errors.append(str(exc))
    except (OSError, ValueError, TypeError):
        errors.append("runtime.invalid_config")
    report["ready"] = not errors
    return report

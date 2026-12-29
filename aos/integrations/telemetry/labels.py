"""Capture labels at invocation time, before a checkout changes versions."""

import json
import os
import re
from pathlib import Path
from uuid import UUID

from aos.adapters.harness import AGENT_KEY, SESSION_KEYS
from aos.core.diagnostics import scrub
from aos.host import skills
from aos.observe import settings


def worktree(layers, primary):
    checkout = Path(layers["worktree"])
    if checkout == primary:
        return "primary"
    marker = checkout / ".git"
    if marker.is_file() and not marker.is_symlink():
        with marker.open() as stream:
            line = stream.readline(4096).strip()
        if line.startswith("gitdir: "):
            name = Path(line[8:]).name
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name) and scrub(name) == name:
                return name


def canonical(value):
    try:
        return str(UUID(value))
    except (TypeError, AttributeError, ValueError):
        return None


def labels(layers, db, token, command=None):
    result = {}
    tag = layers["runtime"]["telemetry"].get("tag")
    if tag and scrub(tag) == tag:
        result["tag"] = tag
    if config := settings.remember(layers):
        result["config"] = {"hash": config}
    try:
        primary = Path(layers["sources"]["project.id"]).parents[2]
        if name := worktree(layers, primary):
            result["worktree"] = name
    except Exception:
        pass
    try:
        if version := skills.manifest(primary)[0]:
            if re.fullmatch(r"[A-Za-z0-9_.:+@-]{1,80}", version) and scrub(version) == version:
                result["skills"] = version
    except Exception:
        pass
    sessions = {family: canonical(os.environ.get(key)) for family, key in SESSION_KEYS.items()}
    try:
        if token:
            token.check(db)
            row = db.execute("SELECT instance, dispatch FROM executions WHERE id=? AND seat=?",
                             (token.execution, token.seat)).fetchone()
            identity = json.loads(row[0])
            native = canonical(identity[2])
            if row[1] and identity[4] == os.environ.get(AGENT_KEY, ""):
                facts = json.loads(row[1])
                if command in ("seat start", "seat takeover"):
                    result["dispatch"] = facts
                if native and native in sessions.values():
                    from aos.core.dispatch import model_labels
                    result.update(model_labels(facts))
        else:
            native = next(filter(None, sessions.values()), None)
        if native:
            result.update(session=native, session_from="seat" if token else "env")
            for family, value in sessions.items():
                if value == native:
                    result["harness"] = family
                    break
    except Exception:
        pass
    agent = os.environ.get(AGENT_KEY, "")
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", agent) and scrub(agent) == agent:
        result["agent"] = agent
    return result

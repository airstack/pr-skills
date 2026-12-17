"""Read through the local T3 interface. This adapter never changes a thread."""

import json
import os
import subprocess
from pathlib import Path

from aos.core.api import Refused


def show(thread, *, timeout=5):
    if not thread or thread.startswith("-"):
        raise Refused("thread.invalid_route")
    try:
        output = subprocess.run(
            ["t3", "thread", "show", thread, "--json", "--messages", "0"],
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        row = json.loads(output.stdout)["thread"]
        if row["threadId"] != thread:
            raise Refused("thread.id_mismatch")
        return row
    except (
        subprocess.SubprocessError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
    ) as exc:
        raise Refused("thread.read_failed") from exc


def top(thread):
    seen = set()
    while thread and thread not in seen and len(seen) < 16:
        seen.add(thread)
        row = show(thread)
        if row.get("relationshipToParent") != "subagent":
            return row
        thread = row.get("parentThreadId")
    raise Refused("thread.broken_parent_chain")


def basis(thread):
    if thread.get("pinned") is True:
        return "pinned"
    path = (
        Path(os.environ.get("T3CODE_HOME", Path.home() / ".t3"))
        / "userdata/settings.json"
    )
    if path.exists() and thread.get("projectId"):
        settings = json.loads(path.read_text())
        override = (settings.get("projectSettingsOverrides") or {}).get(
            thread["projectId"]
        ) or {}
        value = override.get("sidebarAutoSettleOnMerge")
        if (
            settings.get("sidebarAutoSettleOnMerge") if value is None else value
        ) is False:
            return "disabled"
    raise Refused("thread.pin_supervisor_before_landing")

"""Optional public attribution hints. Never use these for account selection."""

import json
import os
import re
import subprocess
from functools import lru_cache


@lru_cache(maxsize=1)
def _configured(thread):
    try:
        result = subprocess.run(
            ["t3", "thread", "configure", "--json", thread],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=3,
        )
        info = json.loads(result.stdout)
        if not isinstance(info, dict):
            return {}
        settings = {
            item.get("id"): item.get("value")
            for item in info.get("options", [])
            if isinstance(item, dict)
        }
        return {
            "runtime": "t3",
            "harness": {"claudeAgent": "claude", "codex": "codex"}.get(
                info.get("instanceId")
            ),
            "model": info.get("model"),
            "effort": settings.get("effort") or settings.get("reasoningEffort"),
        }
    except (OSError, subprocess.SubprocessError, TypeError, ValueError, RecursionError):
        return {}


def public_actor(person):
    thread = os.environ.get("T3CODE_THREAD_ID", "")
    if (
        not thread
        or thread.startswith("-")
        or all(person.get(k) for k in ("runtime", "harness", "model", "effort"))
    ):
        return person
    hints = {
        k: v
        for k, v in _configured(thread).items()
        if not person.get(k)
        and isinstance(v, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", v)
    }
    if "model" in hints:
        hints["modelSource"] = "thread"
    return {**person, **hints}

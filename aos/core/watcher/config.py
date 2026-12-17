"""Read only literal watcher settings. Do not evaluate repository shell code."""

import json
import re
from dataclasses import dataclass

from ..local_config import primary


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    timeout: int = 1800
    normal: int = 10
    low: int = 300
    fallback: bool = True
    fallback_after: int = 120


def overlay(values, watch):
    if not isinstance(watch, dict) or watch.keys() - {
        "unified",
        "timeout",
        "batch",
        "fallback",
        "fallbackAfter",
    }:
        raise ValueError("invalid watch config")
    batch = watch.get("batch", {})
    if not isinstance(batch, dict) or batch.keys() - {"normal", "low"}:
        raise ValueError("invalid watch.batch")
    for key, value in {**watch, **batch}.items():
        if key == "batch":
            continue
        if key in ("unified", "fallback"):
            valid = type(value) is bool
        else:
            valid = type(value) is int and (0 if key in batch else 1) <= value <= 86400
        if not valid:
            raise ValueError("invalid watch." + key)
        values[
            {"unified": "enabled", "fallbackAfter": "fallback_after"}.get(key, key)
        ] = value


def settings(root):
    values = {}
    # Managed state is in the common Git directory. Use the primary config.
    config = primary(root.parent) / ".aos-pr-skills/config"
    for file in (
        config / "pr-skills.env",
        config / "pr-skills.local.env",
        root / "watch.env",
    ):
        if file.is_file():
            for line in file.read_text().splitlines():
                if not re.match(
                    r"^\s*(?:export\s+)?AOS_(?:UNIFIED_WATCH|WATCH_TIMEOUT)\b", line
                ):
                    continue
                match = re.fullmatch(
                    r"""\s*(?:export\s+)?(AOS_UNIFIED_WATCH|AOS_WATCH_TIMEOUT)\s*=\s*(["']?)([a-z0-9]+)\2\s*(?:#.*)?""",
                    line,
                )
                if not match:
                    raise ValueError("invalid watcher setting")
                values[match[1]] = match[3]
    enabled = values.get("AOS_UNIFIED_WATCH", "no")
    timeout = int(values.get("AOS_WATCH_TIMEOUT", "1800"))
    if enabled not in ("yes", "no") or not 1 <= timeout <= 86400:
        raise ValueError("invalid watcher setting")
    options = {"enabled": enabled == "yes", "timeout": timeout}
    for name in ("config.json", "config.local.json"):
        path = config / name
        if path.is_symlink():
            raise ValueError("linked watcher config")
        if path.is_file():
            data = json.loads(path.read_bytes())
            if not isinstance(data, dict):
                raise ValueError("invalid watcher config")
            overlay(options, data.get("watch", {}))
    return Settings(**options)

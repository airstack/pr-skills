"""Read only literal watcher settings. Do not evaluate repository shell code."""

import re
from dataclasses import dataclass

from ..local_config import primary


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    timeout: int = 1800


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
    return Settings(enabled == "yes", timeout)

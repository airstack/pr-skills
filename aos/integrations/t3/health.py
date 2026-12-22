"""Best-effort telemetry. No credential material or remote diagnostics."""
import hashlib
import os
from pathlib import Path
import shutil
import json
lazy from . import auth
import time

from . import settings


def read(root):
    try:
        if settings.private(root):
            data = json.loads((root / "health.json").read_text())
            if isinstance(data, dict) and isinstance(data.get("breaker", {}), dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def update(root, deadline, reason=None):
    now = time.time()
    try:
        with settings.lock(root, "health.lock", min(deadline, time.monotonic()+.2)):
            data = read(root)
            if not reason and not data.get("breaker", {}).get("open") and now-data.get("last_ok", 0) < 60:
                return
            data["breaker"] = dict(open=bool(reason), reason=reason, until=now+60 if reason else 0)
            if not reason:
                data["last_ok"] = now
            settings.save(root / "health.json", data)
    except (OSError, TypeError, ValueError):
        pass


def warnings(cfg, metadata, reason, cli, woke, denied):
    suffix = "using CLI" if cli else "seat status unknown"
    manual = cfg["pairing"] == "manual"
    pair = "run aos t3 mcp pair" + (" --code -" if manual else "")
    current = metadata.get("current") or {}
    renewal = metadata.get("state", {}).get("renewal", {})
    if denied:
        yield f"T3 MCP access too low for {denied}'s thread · raise mcp.access and run aos t3 mcp pair"
    if reason == "environment":
        yield f"T3 MCP endpoint is a different T3 environment · {suffix} · aos t3 status"
    elif reason == "settings":
        yield "T3 MCP sign-in does not match settings · run aos t3 mcp pair"
    elif reason == "rejected":
        yield "T3 MCP sign-in revoked or rejected · " + pair
    elif reason == "expired":
        yield "T3 MCP sign-in expired · " + (pair if manual else "renewing in the next refresh")
    elif reason and reason != "environment unknown":
        yield f"T3 MCP unavailable ({reason}) · {suffix} · aos t3 status"
    if current and manual and 0 < (seconds := current["expires_at"]-time.time()) <= 432000:
        yield f"T3 MCP sign-in expires in {int(seconds/86400)}d · {pair}"
    if not manual and renewal.get("failures", 0) >= 2:
        yield f"T3 MCP renewal failed ({renewal['last_reason']}) · {pair}"
    if woke and current.get("grant") == "read":
        yield "T3 MCP sign-in is read-only · " + ("wakes use CLI" if cli else "wakes unavailable")


def environment(root, deadline=None, *, force=False):
    home = str(Path(os.getenv("T3CODE_HOME") or "~/.t3").expanduser().resolve())
    path = root / ("cli-env-" + hashlib.sha256(home.encode()).hexdigest() + ".json")
    if not settings.private(root) or not shutil.which("t3"):
        return None
    if not force:
        try:
            entry = json.loads(path.read_text())
            if entry["home"] == home and 0 <= time.time()-entry["at"] < (3600 if deadline else 7200):
                return entry["environment_id"]
        except (KeyError, TypeError, OSError, ValueError):
            pass
    if deadline is None:
        return None
    try:
        data = auth.cli(deadline, "mcp", "url", "--json")
        env = auth.descriptor(data.get("url") or data["mcpUrl"], deadline)
        settings.save(path, dict(home=home, at=time.time(), environment_id=env))
        return env
    except (KeyError, TypeError, AttributeError, OSError, ValueError):
        path.unlink(missing_ok=True)
        return None

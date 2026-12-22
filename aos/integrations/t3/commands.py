"""Machine commands. Never construct a Host or bind a seat."""
import aos
import argparse
from datetime import datetime, timezone
import os
import shutil
import sys
import time

from . import auth, health, settings
from .registration import THREAD_ID
from .transport import T3Error
from .transport.auto import AutoTransport, INVALID
lazy from .transport.mcp import load_client


def transport(root, layers):
    mode = (layers or {}).get("runtime", {}).get("t3", {}).get("mcp", "auto")
    return AutoTransport(root, mode)


def summary(root, layers):
    """Local status without endpoints, credential details or remote diagnostics."""
    adapter = transport(root, layers)
    try:
        _, _, reason = adapter.inspect()
        cli = bool(shutil.which("t3"))
        active = layers.get("project", {}).get("adapters", {}).get("harness") == "t3" or os.getenv(THREAD_ID)
        known = ("off", "settings", "rejected", "expired", "environment", "environment unknown", "CLI missing")
        mcp = reason or "ready"
        if reason and reason not in known:
            mcp = "breaker open"
        return dict(cli=cli, mcp=mcp), bool(adapter.health() or (active and not cli and reason))
    except (*INVALID, OverflowError):
        raise T3Error("Invalid T3 settings") from None


def status(root, layers, check):
    adapter = transport(root, layers)
    project = adapter.project
    source = (layers or {}).get("sources", {}).get("runtime.t3.mcp", "built-in default")
    cfg, _, reason = adapter.inspect()
    metadata = auth.load_metadata(root)
    entry = metadata["current"]
    expiry = datetime.fromtimestamp(entry["expires_at"], timezone.utc).date() if entry else "-"
    telemetry = health.read(root)
    breaker = telemetry.get("breaker", {})
    renewal = metadata["state"].get("renewal", {})
    last_ok = telemetry.get("last_ok")
    age = f"{int((time.time()-last_ok)/60)}m ago" if last_ok else "unknown"
    until = breaker.get("until", 0)
    circuit = breaker.get("reason") if until > time.time() else "closed"
    lines = [
        "T3",
        f"  cli          {'on PATH' if shutil.which('t3') else 'missing'} · environment {health.environment(root) or 'unknown'}",
        f"  mcp          {project} · {reason or 'in use'} · {source} · t3/config.jsonc enabled={cfg['enabled']}",
        f"  endpoint     {cfg['url']} · environment {entry.get('environment_id', 'unknown')}",
        f"  sign-in      {entry.get('grant', 'none')} · expires {expiry} · pairing {cfg['pairing']} · access {cfg['access']}",
        f"  state        {metadata['state'].get('credential', 'none')} · retired {metadata['retired']}",
        f"  renewal      {renewal.get('failures', 0)} failures · {renewal.get('last_reason') or 'no error'}",
        f"  health       breaker {circuit} · last success {age}",
    ]
    if check:
        for method in ("CLI", "MCP"):
            start = time.monotonic()
            try:
                if method == "CLI":
                    auth.cli(start+5, "project", "list", "--json")
                elif entry and entry["settings"] == settings.identity(cfg):
                    client = load_client(root, entry, None)
                    try:
                        client.call("t3_project_list", {}, start+5)
                    finally:
                        client.close()
                else:
                    raise T3Error("T3 unavailable")
                result = "ok"
            except INVALID:
                result = "unavailable"
            lines.append(f"  {method} check    {result} · {(time.monotonic()-start)*1000:.0f} ms")
    return "\n".join(lines), adapter.health()


def command(words, home, layers, *, dry_run):
    root = home / "t3"
    usage = "aos t3 status [--check] | mcp enable [--url URL] [--access LEVEL] [--pairing auto|manual] [--code -] | mcp pair [--code -] | mcp disable"
    if "--help" in words:
        return usage, []
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    if words[:1] == ["status"]:
        action, args = "status", words[1:]
        parser.add_argument("--check", action="store_true")
    elif len(words) >= 2 and words[0] == "mcp" and words[1] in ("enable", "pair", "disable"):
        action, args = words[1], words[2:]
        if action == "enable":
            parser.add_argument("--url")
            parser.add_argument("--pairing", choices=("auto", "manual"))
            parser.add_argument("--access", choices=settings.ACCESS)
        if action != "disable":
            parser.add_argument("--code", choices=("-",))
    else:
        raise T3Error(usage)
    try:
        if aos.trace:
            aos.trace.parsers.append(parser)
            aos.trace.command = "t3 status" if action == "status" else "t3 mcp " + action
            if not dry_run and action != "status":
                aos.trace.mode = "write"
        flags = parser.parse_args(args)
    except argparse.ArgumentError:
        raise T3Error(usage) from None
    if dry_run:
        return f"Would run aos t3 {action if action == 'status' else 'mcp '+action}", []
    try:
        if action == "status":
            return status(root, layers, flags.check)
        warnings = []
        with settings.lock(root, "pair.lock", time.monotonic()+30):
            deadline = time.monotonic()+60
            cfg = settings.machine(root)
            auth.recover(root, deadline)
            if action == "disable":
                return "T3 MCP disabled", auth.disable(root, cfg, deadline)
            if action == "enable":
                cfg.update({k: v for k, v in vars(flags).items() if k in cfg and v is not None})
                cfg.update(enabled=True, url=settings.normalize(cfg["url"]))
            if cfg["pairing"] == "manual" and not flags.code:
                raise T3Error("Manual pairing requires --code -")
            if flags.code and cfg["pairing"] != "manual":
                raise T3Error("Use --pairing manual with --code -")
            if not shutil.which("t3") and cfg["pairing"] == "manual":
                warnings.append("AOS cannot check this environment · you assert it is the agents' environment")
            auth.pair(root, cfg, deadline, warnings=warnings, enable=action == "enable",
                      code=sys.stdin.readline().strip() if flags.code else None)
            return "T3 MCP enabled" if action == "enable" else "T3 MCP paired", warnings
    except T3Error:
        raise
    except INVALID:
        raise T3Error("T3 operation failed") from None

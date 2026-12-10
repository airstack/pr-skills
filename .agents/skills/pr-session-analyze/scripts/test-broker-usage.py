#!/usr/bin/env python3
"""test-broker-usage.py — an `AOS_TEST_USAGE_CMD` adapter for test-broker (#93).

    test-broker-usage.py [--runs] [--format aos-test-usage] --days <n> --repo <owner/repo>

Set it in `.aos-pr-skills/config/pr-skills.env`:

    AOS_TEST_USAGE_CMD=".agents/skills/pr-session-analyze/scripts/test-broker-usage.py --runs --format aos-test-usage"

It runs `test-broker usage --runs --json --days <n> --repo <owner/repo>` and prints the same runs in the
run_usage.py JSON contract (its only reader):
- `where` as is (`boat`, `ssh`, `local`, `advised`); `hosts` from `shards[].box`;
- `boatWhy` becomes `localReason`; `steer.checks[{check, mode}]` becomes `checks[{name, mode}]`;
- `today.boxHours` becomes `remoteHours`, `today.target` becomes `targetHours`;
- a `startedAt` with no offset is UTC. Other run fields pass through.

When test-broker gets a native output mode (airstack/test-broker#60), this adapter changes to use it.

Exit 0 with the JSON on stdout. Exit 1 with one line on stderr when test-broker is not on the PATH, its call fails,
or it prints no JSON object; the digest then prints "No data: …". Exit 2 on a bad argument.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone

FORMAT = "aos-test-usage"


def fail(msg: str) -> int:
    print(f"test-broker-usage.py: {msg}", file=sys.stderr)
    return 1


def utc(value) -> str | None:
    """An ISO time with an offset; one with none is UTC. Left as is when it does not parse."""
    if not isinstance(value, str):
        return value
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return (ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts).isoformat()


def run(raw: dict) -> dict:
    out = {k: v for k, v in raw.items() if k not in ("boatWhy", "steer", "shards")}
    if "startedAt" in raw:
        out["startedAt"] = utc(raw["startedAt"])
    if raw.get("boatWhy") is not None:
        out["localReason"] = raw["boatWhy"]
    shards = raw.get("shards") if isinstance(raw.get("shards"), list) else []
    hosts = [s["box"] for s in shards if isinstance(s, dict) and isinstance(s.get("box"), str)]
    if hosts:
        out["hosts"] = list(dict.fromkeys(hosts))
    steer = raw.get("steer") if isinstance(raw.get("steer"), dict) else {}
    checks = steer.get("checks") if isinstance(steer.get("checks"), list) else []
    if checks:
        out["checks"] = [{"name": c.get("check"), "mode": c.get("mode", "log")} for c in checks if isinstance(c, dict)]
    return out


def convert(data: dict) -> dict:
    out: dict = {}
    today = data.get("today")
    if isinstance(today, dict) and today:
        out["today"] = {
            "day": today.get("day"),
            "remoteHours": today.get("boxHours"),
            "targetHours": today.get("target"),
        }
    out["runs"] = [run(r) if isinstance(r, dict) else r for r in data.get("runs") or []]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(prog="test-broker-usage.py", description=__doc__.splitlines()[0])
    ap.add_argument("--days", required=True, type=int)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--runs", action="store_true", help="accepted: the runs are always listed")
    ap.add_argument("--format", default=FORMAT, choices=[FORMAT])
    a = ap.parse_args()
    if not shutil.which("test-broker"):
        return fail("test-broker is not on the PATH")
    argv = ["test-broker", "usage", "--runs", "--json", "--days", str(a.days), "--repo", a.repo]
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=110)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return fail(f"test-broker usage did not finish: {type(exc).__name__}")
    if out.returncode != 0:
        return fail(f"test-broker usage exited {out.returncode}: {(out.stderr or out.stdout).strip()[:120]}")
    try:
        data = json.loads(out.stdout)
    except ValueError:
        return fail("test-broker usage printed no JSON")
    if not isinstance(data, dict):
        return fail("test-broker usage printed JSON that is not an object")
    print(json.dumps(convert(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

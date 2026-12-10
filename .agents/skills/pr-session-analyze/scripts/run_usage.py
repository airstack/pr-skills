"""run_usage.py — the digest's test-run usage section: where test runs went, and what they cost.

analyze_fleet.py calls `section()`. It runs the repo's `AOS_TEST_USAGE_CMD` (optional, install.md) as
`<cmd> --days <n> --repo <owner/repo>` and reads its JSON on stdout. Unset: no section, and nothing runs (#93).

The JSON contract (every field is optional; unknown fields are ignored):

    {"today": {"day": "<YYYY-MM-DD>", "remoteHours": <n>, "targetHours": <n>},
     "runs": [{"startedAt": "<ISO time; no offset = UTC>", "suite": "<name>", "shape": "whole" | "<other>",
               "where": "<the place it ran>", "hosts": ["<host>", ...],
               "localReason": "<why it ran on this machine>", "exitCode": <n>, "cpuMin": <n>, "planHours": <n>,
               "secs": <n>, "worktree": "<path>", "heavy": <bool>,
               "checks": [{"name": "<check>", "mode": "log" | "<other>"}]}]}

`where` is a free string, the real place a run went. Known values: `boat` and `ssh` (remote runners), `local` (this
machine; `localReason` says why) and `advised` (not run). The digest counts runs per value. `exitCode` 3 means the
remote runner did not start. `checks` with mode `log` are runs the tool would have steered off but let run. A run
that bypassed the tool is not in its record, so a low local count proves nothing alone: the transcript sections show
those. A reply that is not an object, or a run that is not one, gives "No data: …" for this section only.

For test-broker, `test-broker-usage.py` (next to this file) is the adapter.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

KEY = "AOS_TEST_USAGE_CMD"
KNOWN_WHERE = ("boat", "ssh", "local", "advised")


def started(run: dict) -> datetime | None:
    """A run's start time; one with no offset is UTC. None when it does not parse."""
    try:
        ts = datetime.fromisoformat(str(run.get("startedAt", "")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts


def repo_slug(root: Path) -> str | None:
    url = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True)
    m = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", url.stdout.strip())
    return m.group(1) if m else None


def ask(command: str, root: Path, since: datetime, until: datetime) -> tuple[dict | None, str]:
    """The usage JSON for this repo over the window, or None and why not."""
    slug = repo_slug(root)
    if not slug:
        return None, "no origin remote to name the repo by"
    days = max(1, (datetime.now(until.tzinfo).date() - since.date()).days + 1)
    try:
        argv = shlex.split(command) + ["--days", str(min(days, 366)), "--repo", slug]
        out = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return None, f"{KEY} did not run: {type(exc).__name__}"
    if out.returncode != 0:
        return None, f"{KEY} exited {out.returncode}: {(out.stderr or out.stdout).strip()[:120]}"
    try:
        return json.loads(out.stdout), ""
    except ValueError:
        return None, f"{KEY} printed no JSON"


def owner_of(worktree: str, recs: list[dict]) -> str:
    """The session that ran in a worktree: its role and title."""
    best = None
    for r in [*recs, *(s for r in recs for s in r["subagents"])]:
        cwd = r.get("cwd") or ""
        root = worktree.rstrip("/")
        inside = cwd == root or cwd.startswith(root + "/")
        if root and inside and (best is None or r["turns"] > best["turns"]):
            best = r
    return f"{best['role']}: {(best['title'] or best['description'] or best['session'][:8])[:40]}" if best else "?"


def section(conf: dict[str, str], root: Path, since: datetime, until: datetime, recs: list[dict], top: int,
            table) -> list[str]:  # fmt: skip
    command = (conf.get(KEY) or "").strip()
    if not command:
        return []
    data, why = ask(command, root, since, until)
    lines = ["", f"## Test runs ({KEY})", ""]
    if data is None:
        return lines + [f"No data: {why}."]
    if not isinstance(data, dict):
        return lines + [f"No data: {KEY} printed JSON that is not an object."]
    raw = data.get("runs") or []
    if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
        return lines + [f"No data: {KEY} printed a run that is not an object."]
    try:
        return lines + body(data, raw, since, until, recs, top, table)
    except (TypeError, ValueError, AttributeError) as exc:  # a field of the wrong type: this section only
        return lines + [f"No data: {KEY} printed a field of the wrong type ({type(exc).__name__})."]


def body(data: dict, raw: list[dict], since: datetime, until: datetime, recs: list[dict], top: int,
         table) -> list[str]:  # fmt: skip
    lines: list[str] = []
    runs = [r for r in raw if (ts := started(r)) and since <= ts < until]
    where = Counter(str(r.get("where") or "?") for r in runs)
    places = [*KNOWN_WHERE, *sorted(set(where) - set(KNOWN_WHERE))]
    failed = sum(1 for r in runs if r.get("exitCode") not in (0, None))
    no_start = sum(1 for r in runs if r.get("exitCode") == 3)
    cpu = sum(r.get("cpuMin") or 0 for r in runs)
    plan = sum(r.get("planHours") or 0 for r in runs)
    lines.append(f"Runs: {len(runs)} ({', '.join(f'{w} {where[w]}' for w in places)}); failed {failed}; "
                 f"remote runner did not start (exit 3) {no_start}; {cpu:.0f} CPU-min; {plan:.1f} plan hours. "
                 "Runs that bypass the tool are not here.")  # fmt: skip
    t = data.get("today")
    if isinstance(t, dict) and t:
        lines.append(
            f"Today ({t.get('day')}): {t.get('remoteHours')} remote hours against a target of {t.get('targetHours')}."
        )
    hosts = Counter(h for r in runs for h in (r.get("hosts") or []) if isinstance(h, str))
    if hosts:
        lines += ["", "Runs by host: " + ", ".join(f"{h} {n}" for h, n in hosts.most_common(8))]
    kinds: dict[tuple, Counter] = defaultdict(Counter)
    for r in runs:
        k = kinds[(r.get("suite"), r.get("shape"))]
        k["runs"] += 1
        k["at:" + str(r.get("where") or "?")] += 1
        k["cpu"] += r.get("cpuMin") or 0
        k["secs"] += r.get("secs") or 0
    if kinds:
        lines += ["", "By suite:", ""]
        rows = [[s, sh, k["runs"], ", ".join(f"{w[3:]} {n}" for w, n in k.items() if w.startswith("at:")),
                 f"{k['cpu']:.0f}", f"{k['secs'] / 60:.0f}m"]
                for (s, sh), k in sorted(kinds.items(), key=lambda kv: -kv[1]["cpu"])[:top]]  # fmt: skip
        lines += table(["suite", "shape", "runs", "where", "CPU-min", "wall"], rows, ":---|:---|---:|:---|---:|---:")
    local_why = Counter(r.get("localReason") or "?" for r in runs if r.get("where") == "local")
    if local_why:
        lines += ["", "Ran on this machine, by reason: " + "; ".join(f"{k} {n}" for k, n in local_why.most_common(5))]
    checks = Counter(c.get("name") for r in runs for c in (r.get("checks") or []) if c.get("mode", "log") == "log")
    if checks:
        lines += ["", "Runs the tool would steer off (log mode: they ran): "
                  + ", ".join(f"{k} {n}" for k, n in checks.most_common())]  # fmt: skip
    heavy = Counter(r.get("worktree") or "?" for r in runs if r.get("shape") == "whole" or r.get("heavy"))
    if heavy:
        lines += ["", "Whole or heavy runs by worktree:", ""]
        rows = [[Path(w).name, n, owner_of(w, recs)] for w, n in heavy.most_common(min(top, 8))]
        lines += table(["worktree", "runs", "session"], rows, ":---|---:|:---")
    return lines

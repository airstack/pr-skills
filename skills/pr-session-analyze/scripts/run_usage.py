"""run_usage.py — the digest's test-run usage section: where test runs went, and what they cost.

analyze_fleet.py calls `section()`. It runs the repo's `AOS_TEST_USAGE_CMD` (optional, install.md) as
`<cmd> --days <n> --repo <owner/repo>` and reads its JSON on stdout. Unset: no section, and nothing runs (#93).

The contract is test-broker's usage schema `test-broker-usage/2` (airstack/test-broker#60, #110). These are the only
fields this script reads, so another test runner can print the same subset:

    {"schema": "test-broker-usage/2",
     "providers": [{"id": "<id>", "billing": {"unit": "<unit>" | null},
                    "meters": [{"metric": "billedUnits" | "busyHours" | "<other>", "scope": "machine" | "<other>",
                                "window": {"size": "day" | "<other>", "rolling": <bool> | null},
                                "unit": "<unit>", "used": <n> | null, "policy": {"target": <n> | null} | null}]}],
     "runs": [{"startedAt": "<ISO time; no offset = UTC>", "suite": "<name>", "shape": "whole" | "<other>",
               "where": "remote" | "local" | "advised" | "<other>",
               "whereReason": "<code>" | null, "whereMessage": "<text>" | null,
               "exitCode": <n>, "cpuMin": <n>, "secs": <n>, "worktree": "<path>", "heavy": <bool>,
               "checks": [{"name": "<check>", "mode": "log" | "<other>"}],
               "providers": [{"id": "<id>", "billedUnits": <n> | null, "busyHours": <n> | null}],
               "shards": [{"host": "<host>" | null}]}]}

`schema` must be `test-broker-usage/2` or `test-broker-usage/2.<x>`. Any other gives "No data: …" with the schema
name. There is no v1 fallback. Unknown fields are ignored. Every enum is open: a new `where`, `whereReason` or
provider kind counts under its own name. A missing field reads as null.

`where` is `remote` (`providers[].id` says which; a split run lists each provider), `local` (this machine;
`whereReason` is the code, `whereMessage` the text) or `advised` (not run). `exitCode` 3 means the remote runner did
not start. `billedUnits` is in the provider's `billing.unit` and is never summed across providers. `busyHours` is
wall-clock hours and is summed. "Today" is, per provider, its day meters of `scope: machine`: `billedUnits` (`used`
against `policy.target`) and `busyHours`. `checks` with mode `log` are runs the tool would have steered off but let
run. A run that bypassed the tool is not in its record, so a low local count proves nothing alone: the transcript
sections show those. A reply that is not an object, or a run that is not one, gives "No data: …" for this section
only.

Never printed (#110): `providers[].account`, `providers[].details`, `machine.id`, `runs[].machine`. This script does
not read them.

For test-broker, `test-broker-usage.py` (next to this file) is the adapter: it passes
`test-broker usage --runs --json` through.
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
SCHEMA = "test-broker-usage/2"
KNOWN_WHERE = ("remote", "local", "advised")


def started(run: dict) -> datetime | None:
    """A run's start time; one with no offset is UTC. None when it does not parse."""
    try:
        ts = datetime.fromisoformat(str(run.get("startedAt", "")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts


def schema_ok(value) -> bool:
    """`test-broker-usage/2`, or a later minor of it (`test-broker-usage/2.1`); never `/20` or `/1`."""
    return isinstance(value, str) and (value == SCHEMA or value.startswith(SCHEMA + "."))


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
    if not schema_ok(data.get("schema")):
        name = json.dumps(data.get("schema"))[:60]
        return lines + [f"No data: {KEY} printed schema {name}; this digest reads {SCHEMA} only."]
    raw = data.get("runs") or []
    if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
        return lines + [f"No data: {KEY} printed a run that is not an object."]
    try:
        return lines + body(data, raw, since, until, recs, top, table)
    except (TypeError, ValueError, AttributeError) as exc:  # a field of the wrong type: this section only
        return lines + [f"No data: {KEY} printed a field of the wrong type ({type(exc).__name__})."]


def num(x: float) -> str:
    return f"{x:.1f}"


def units(data: dict) -> dict[str, str]:
    """Each provider's billing unit, by provider id."""
    out = {}
    for p in data.get("providers") or []:
        unit = (p.get("billing") or {}).get("unit")
        if p.get("id") is not None and unit:
            out[str(p["id"])] = str(unit)
    return out


def today(data: dict) -> list[str]:
    """One line per provider from its machine-scope day meters: billed units against the target, and busy hours."""
    lines = []
    for p in data.get("providers") or []:
        rows: dict[str, dict] = {}
        for m in p.get("meters") or []:
            window = m.get("window") or {}
            if m.get("scope") == "machine" and window.get("size") == "day" and window.get("rolling") is not True:
                rows.setdefault(str(m.get("metric")), m)
        billed, busy = rows.get("billedUnits"), rows.get("busyHours")
        parts = []
        if billed and billed.get("used") is not None:
            unit = billed.get("unit") or (p.get("billing") or {}).get("unit") or "units"
            target = (billed.get("policy") or {}).get("target")
            of = f" of a {num(target)} target" if target is not None else ""
            parts.append(f"{num(billed['used'])} {unit} billed{of} today")
        if busy and busy.get("used") is not None:
            parts.append(f"{num(busy['used'])} h busy")
        if parts:
            lines.append(f"{p.get('id')}: {'; '.join(parts)}")
    return lines


def billed_by(runs: list[dict]) -> tuple[dict[str, float], float]:
    """Billed units per provider (never summed across providers), and busy hours over all of them."""
    billed: dict[str, float] = defaultdict(float)
    busy = 0.0
    for r in runs:
        for p in r.get("providers") or []:
            if p.get("billedUnits") is not None:
                billed[str(p.get("id"))] += p["billedUnits"]
            busy += p.get("busyHours") or 0
    return billed, busy


def body(data: dict, raw: list[dict], since: datetime, until: datetime, recs: list[dict], top: int,
         table) -> list[str]:  # fmt: skip
    lines: list[str] = []
    unit = units(data)
    runs = [r for r in raw if (ts := started(r)) and since <= ts < until]
    where = Counter(str(r.get("where") or "?") for r in runs)
    places = [*KNOWN_WHERE, *sorted(set(where) - set(KNOWN_WHERE))]
    by_provider = Counter(
        pid for r in runs for pid in dict.fromkeys(str(p.get("id")) for p in r.get("providers") or [])
    )
    failed = sum(1 for r in runs if r.get("exitCode") not in (0, None))
    no_start = sum(1 for r in runs if r.get("exitCode") == 3)
    cpu = sum(r.get("cpuMin") or 0 for r in runs)
    billed, busy = billed_by(runs)
    on = ", ".join(f"{k} {n}" for k, n in by_provider.most_common()) or "none"
    cost = ", ".join(f"{k} {num(v)} {unit.get(k, 'units')}" for k, v in sorted(billed.items())) or "none"
    lines.append(f"Runs: {len(runs)} ({', '.join(f'{w} {where[w]}' for w in places)}); by provider: {on}; "
                 f"failed {failed}; remote runner did not start (exit 3) {no_start}; {cpu:.0f} CPU-min; "
                 f"{num(busy)} busy hours; billed: {cost}. Runs that bypass the tool are not here.")  # fmt: skip
    if t := today(data):
        lines += ["", "Today, by provider (machine day meters):", "", *(f"- {x}" for x in t)]
    hosts = Counter(
        h for r in runs for h in dict.fromkeys(s.get("host") for s in r.get("shards") or []) if isinstance(h, str)
    )
    if hosts:
        lines += ["", "Runs by host: " + ", ".join(f"{h} {n}" for h, n in hosts.most_common(8))]
    kinds: dict[tuple, Counter] = defaultdict(Counter)
    for r in runs:
        k = kinds[(r.get("suite"), r.get("shape"))]
        k["runs"] += 1
        k["at:" + str(r.get("where") or "?")] += 1
        k["cpu"] += r.get("cpuMin") or 0
        k["secs"] += r.get("secs") or 0
        b, h = billed_by([r])
        k["busy"] += h
        for pid, v in b.items():
            k["bill:" + pid] += v
    if kinds:
        lines += ["", "By suite:", ""]
        rows = [[s, sh, k["runs"], ", ".join(f"{w[3:]} {n}" for w, n in k.items() if w.startswith("at:")),
                 f"{k['cpu']:.0f}", num(k["busy"]),
                 ", ".join(f"{p[5:]} {num(n)}" for p, n in k.items() if p.startswith("bill:")) or "-",
                 f"{k['secs'] / 60:.0f}m"]
                for (s, sh), k in sorted(kinds.items(), key=lambda kv: -kv[1]["cpu"])[:top]]  # fmt: skip
        head = ["suite", "shape", "runs", "where", "CPU-min", "busy h", "billed", "wall"]
        lines += table(head, rows, ":---|:---|---:|:---|---:|---:|:---|---:")
    local = [r for r in runs if r.get("where") == "local"]
    local_why = Counter(str(r.get("whereReason") or "?") for r in local)
    if local_why:
        said: dict[str, str] = {}
        for r in local:
            if msg := " ".join(str(r.get("whereMessage") or "").split())[:80]:
                said.setdefault(str(r.get("whereReason") or "?"), msg)
        lines += ["", "Ran on this machine, by reason: "
                  + "; ".join(f"{k} {n}" + (f' ("{said[k]}")' if k in said else "")
                              for k, n in local_why.most_common(5))]  # fmt: skip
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

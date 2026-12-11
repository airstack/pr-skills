#!/usr/bin/env python3
"""hook-bench.py — the median time of each seat-hook event (#150). A dev tool, not a test.

Usage: scripts/hook-bench.py [--hook <path to aos-seat-hook.py>] [--runs N] [--events e1,e2,...]

It builds a throwaway fixture (a repo with a config.json, a seats dir, a transcript, a stub `t3`), loads a role once,
then runs each event N times as Claude Code does: a new Python process with the hook input on stdin. It prints one
line per event: `BENCH|<event>|median_ms=<n>|min_ms=<n>|runs=<N>`. Events a hook does not know (an older hook has no
tool-batch) print `BENCH|<event>|skipped`.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".agents" / "skills" / "pr-protocol" / "scripts" / "aos-seat-hook.py"
EVENTS = ("skill", "stop", "pre-compact", "post-compact", "tool-batch")


def fixture(tmp: Path) -> tuple[dict, dict]:
    repo = tmp / "repo"
    (repo / ".git").mkdir(parents=True)
    cfg = repo / ".aos-pr-skills" / "config" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"schema": 1, "roles": {}, "compaction": {"*": {"compactAt": "150k"}}}))
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    (bin_dir / "t3").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "t3").chmod(0o755)
    t = tmp / "s1.jsonl"
    usage = {
        "input_tokens": 10,
        "cache_read_input_tokens": 50_000,
        "cache_creation_input_tokens": 0,
        "output_tokens": 9,
    }
    t.write_text(json.dumps({"type": "assistant", "message": {"id": "a", "model": "m", "usage": usage}}) + "\n")
    # AOS_DIR, not AOS_SEATS_DIR: a real seat has no seats-dir override, so the hook finds the dir as it does live.
    env = {k: v for k, v in os.environ.items() if k not in ("AOS_SEATS_DIR", "AOS_PR_SKILLS_ENV")}
    env |= {"AOS_DIR": str(tmp / "state"), "T3CODE_THREAD_ID": "bench", "AOS_T3": "1",
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}  # fmt: skip
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(repo)}
    return env, base


def payload(event: str, base: dict) -> dict:
    return {
        "skill": {**base, "tool_input": {"skill": "pr-coordinator"}},
        "pre-compact": {**base, "trigger": "auto"},
        "tool-batch": {**base, "tool_calls": [{"tool_name": "Read", "tool_input": {"file_path": "/x"}}]},
    }.get(event, base)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--hook", default=str(HOOK))
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--events", default=",".join(EVENTS))
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        env, base = fixture(Path(d))
        hook = [sys.executable, a.hook]

        def run(event: str) -> subprocess.CompletedProcess:
            return subprocess.run([*hook, event], input=json.dumps(payload(event, base)), capture_output=True,
                                  text=True, env=env)  # fmt: skip

        run("skill")
        for event in a.events.split(","):
            if run(event).returncode == 2:
                print(f"BENCH|{event}|skipped")
                continue
            times = []
            for _ in range(a.runs):
                t0 = time.perf_counter()
                run(event)
                times.append((time.perf_counter() - t0) * 1000)
            print(f"BENCH|{event}|median_ms={statistics.median(times):.0f}|min_ms={min(times):.0f}|runs={a.runs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Opt-in Linux probe for actual CLI waiters. Use a synced checkout."""

import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from aos.core.store import Store
from aos.core.watcher import client
from aos.plugins import decode
from aos.plugins.capture.reader import project, records

ROOT = Path(__file__).resolve().parents[1]


def pss(process):
    fields = (
        (Path("/proc") / str(process.pid) / "smaps_rollup").read_text().splitlines()
    )
    return next(int(line.split()[1]) for line in fields if line.startswith("Pss:"))


def ticks(process):
    stat = (Path("/proc") / str(process.pid) / "stat").read_text().split()
    return int(stat[13]) + int(stat[14])


def probe(n):
    workspace = "probe" + uuid4().hex[:8]
    root = ROOT / "local" / workspace
    root.mkdir(mode=0o700, parents=True)
    children = []
    try:
        start = monotonic()
        worker = subprocess.Popen([sys.executable, "-I", "-m", "aos.worker", str(root)])
        children.append(worker)
        while client.status(root)["state"] != "running":
            if worker.poll() is not None or monotonic() - start > 5:
                raise RuntimeError("worker startup failed")
            sleep(0.01)
        ready = monotonic()
        for _ in range(n):
            children.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "aos",
                        "--raw-json",
                        "--workspace",
                        workspace,
                        "watch",
                        "pr/7",
                        "--timeout",
                        "60",
                    ],
                    stdout=subprocess.PIPE,
                )
            )
        while client.status(root).get("waiting") != n:
            if monotonic() - ready > 30:
                raise RuntimeError("could not arm all clients")
            sleep(0.02)
        armed = monotonic()
        rss = [pss(p) for p in children]
        before = sum(map(ticks, children))
        sample = monotonic()
        sleep(2)
        idle = (
            (sum(map(ticks, children)) - before)
            / os.sysconf("SC_CLK_TCK")
            / (monotonic() - sample)
        )
        with closing(Store(root, decode)) as store:
            start_write = monotonic()
            project(records(ROOT / "tests/fixtures/synthetic.jsonl"), store)
            ids = set()
            for child in children[1:]:
                out, _ = child.communicate(timeout=5)
                ids.add(json.loads(out)["delivery"]["id"])
            if len(ids) != 1:
                raise RuntimeError("delivery IDs diverged")
        return {
            "waiters": n,
            "worker_start_ms": round((ready - start) * 1000),
            "all_armed_ms": round((armed - ready) * 1000),
            "total_pss_mib": round(sum(rss) / 1024, 1),
            "worker_pss_mib": round(rss[0] / 1024, 1),
            "idle_cpu_percent": round(idle * 100, 1),
            "import_to_all_exited_ms": round((monotonic() - start_write) * 1000),
        }
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=3)
        for path in root.iterdir():
            path.unlink()
        root.rmdir()


if __name__ == "__main__":
    for count in (1, 10, 100):
        print(json.dumps(probe(count)), flush=True)

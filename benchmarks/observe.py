"""Exercise real SQLite contention in a private offline Git fixture."""

import argparse
import json
import multiprocessing
import os
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

from aos.observe import log, trace


def _writer(root, gate, results, count, pace):
    samples = []
    gate.wait(timeout=60)
    if pace:
        time.sleep(int.from_bytes(os.urandom(2), "big") / 65536 * pace)
    for _ in range(count):
        start = time.perf_counter_ns()
        with (
            trace.invocation(root, "bench.read") as call,
            trace.span("forge.request", kind="client", purpose="monitor"),
        ):
            if pace:
                time.sleep(pace)
            trace.event("forge.response", http_status=200)
            log.trace("forge.response", http_status=200)
        samples.append(
            (
                bool(call.alias),
                getattr(call, "reserve_duration_ns", 0),
                time.perf_counter_ns() - start,
                call.store.busy,
                call.store.losses,
            )
        )
    results.put(samples)


def run(root, writers, count, pace):
    ctx = multiprocessing.get_context("spawn")
    gate = ctx.Barrier(writers)
    results = ctx.Queue()
    jobs = [
        ctx.Process(target=_writer, args=(root, gate, results, count, pace))
        for _ in range(writers)
    ]
    for job in jobs:
        job.start()
    try:
        samples = [sample for _ in jobs for sample in results.get(timeout=90)]
    finally:
        for job in jobs:
            job.join(timeout=5)
            if job.is_alive():
                job.terminate()
                job.join()
    if any(job.exitcode for job in jobs):
        raise RuntimeError("Writer exited unsuccessfully")

    def p95(values):
        ordered = sorted(values)
        return (
            round(ordered[(95 * len(ordered) - 1) // 100] / 1e6, 3) if ordered else None
        )

    with closing(sqlite3.connect(root / ".git/aos/events.sqlite")) as db:
        traces, finished = db.execute(
            "SELECT count(*),count(duration_us) FROM traces JOIN strings ON strings.id=operation_id WHERE value='bench.read'"
        ).fetchone()
        logs = db.execute("SELECT count(*) FROM log_refs").fetchone()[0]
    return {
        "writers": writers,
        "attempts": len(samples),
        "started": traces,
        "finished": finished,
        "lost": len(samples) - finished,
        "logs": logs,
        "busy": sum(s[3] for s in samples),
        "discarded_records": sum(s[4] for s in samples),
        "alias_p95_ms": p95(s[1] for s in samples if s[0]),
        "total_p95_ms": p95(s[2] for s in samples),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--writers", nargs="+", type=int, default=[1, 10, 25, 50])
    parser.add_argument("--pace-ms", type=int, default=0)
    args = parser.parse_args()
    for level in ("off", "trace"):
        for writers in args.writers:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                subprocess.run(["git", "init", "-q", tmp], check=True)
                config = root / ".aos/config"
                config.mkdir(parents=True)
                (config / "config.local.jsonc").write_text(
                    json.dumps({"telemetry": {"logLevel": level}})
                )
                with trace.invocation(root, "bench.warmup") as warmup:
                    pass
                if not warmup.alias:
                    raise RuntimeError("Fixture writer unavailable")
                print(
                    json.dumps(
                        {
                            "level": level,
                            "pace_ms": args.pace_ms,
                            **run(root, writers, args.count, args.pace_ms / 1000),
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()

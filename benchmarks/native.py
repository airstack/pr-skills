"""Measure installed read overhead on a disposable offline checkout."""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from statistics import quantiles
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def measure(repo, env, *argv):
    start = perf_counter_ns()
    subprocess.run(argv, cwd=repo, env=env, stdout=subprocess.DEVNULL, check=True)
    return (perf_counter_ns() - start) / 1e6


def main():
    script = Path(__file__).resolve().parents[1] / "scripts/package.py"
    with TemporaryDirectory() as temp:
        repo = Path(temp) / "repo"
        env = dict(
            os.environ,
            GIT_CONFIG_GLOBAL=os.devnull,
            AOS_RUNTIME_CACHE=str(Path(temp) / "cache"),
        )
        for action in ("build", "prepare"):
            measure(temp, env, sys.executable, script, action, repo)
        measure(repo, env, "git", "init", "-q")
        config = repo / ".aos-pr-skills/config/config.json"
        config.parent.mkdir()
        config.write_text('{"signatures":{"tagFields":["model"]}}')
        measure(repo, env, "git", "add", str(config))
        measure(
            repo,
            env,
            "git",
            "-c",
            "user.name=Benchmark",
            "-c",
            "user.email=bench@example.invalid",
            "commit",
            "-qm",
            "settings",
        )
        measure(repo, env, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
        measure(
            repo,
            env,
            "git",
            "symbolic-ref",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/main",
        )
        args = ("git", "rev-parse", "--git-dir")
        wrapped = (".aos-pr-skills/aos", *args)
        for events in ("on", "off"):
            env["AOS_NATIVE_EVENTS"] = events
            cold = measure(repo, env, *wrapped)
            samples = []
            for _ in range(50):
                baseline = measure(repo, env, *args)
                samples.append(measure(repo, env, *wrapped) - baseline)
            path = repo / ".git/aos/events.sqlite"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                recorded = db.execute(
                    "SELECT count(duration_us) FROM traces"
                ).fetchone()[0]
            if recorded != 51:
                raise RuntimeError(
                    f"Expected 51 completed native traces, got {recorded}"
                )
            print(
                json.dumps(
                    {
                        "events": events,
                        "cumulative_traces": recorded,
                        "first_ms": cold,
                        "p95_added_ms": quantiles(samples, n=20, method="inclusive")[
                            -1
                        ],
                    }
                )
            )


if __name__ == "__main__":
    main()

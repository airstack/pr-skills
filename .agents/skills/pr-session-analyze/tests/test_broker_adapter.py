"""test-broker-usage.py: test-broker's usage JSON in the AOS_TEST_USAGE_CMD contract (#93), with a fake test-broker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ADAPTER = SCRIPTS / "test-broker-usage.py"

BROKER = {
    "today": {"day": "2026-11-18", "boxHours": 5, "target": 4},
    "runs": [
        {"startedAt": "2026-11-18T10:00:00", "suite": "unit", "shape": "whole", "where": "local",
         "boatWhy": "boat did not start", "exitCode": 3, "cpuMin": 30, "secs": 600, "worktree": "/w/a",
         "steer": {"checks": [{"check": "sameTree", "mode": "log"}, {"check": "budget", "mode": "advise"}]}},
        {"startedAt": "2026-11-18T11:00:00Z", "suite": "e2e", "where": "boat",
         "shards": [{"box": "box-1"}, {"box": "box-2"}, {"box": "box-1"}, {"name": "s3"}]},
        {"startedAt": "2026-11-18T12:00:00+02:00", "suite": "e2e", "where": "ssh", "planHours": 0.5},
    ],
}  # fmt: skip


def _run(tmp_path: Path, *args: str, broker: str | None = None, rc: int = 0) -> subprocess.CompletedProcess:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if broker is not None:
        fake = bindir / "test-broker"
        log = tmp_path / "broker.args"
        fake.write_text(f"#!/bin/sh\necho \"$*\" > {log}\ncat <<'J'\n{broker}\nJ\nexit {rc}\n")
        fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin"}
    return subprocess.run([sys.executable, str(ADAPTER), *args], capture_output=True, text=True, env=env)


def test_the_adapter_maps_test_brokers_runs_to_the_contract(tmp_path: Path):
    r = _run(tmp_path, "--runs", "--format", "aos-test-usage", "--days", "2", "--repo", "me/r",
             broker=json.dumps(BROKER))  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "broker.args").read_text() == "usage --runs --json --days 2 --repo me/r\n"
    out = json.loads(r.stdout)
    assert out["today"] == {"day": "2026-11-18", "remoteHours": 5, "targetHours": 4}
    local, boat, ssh = out["runs"]
    assert local["where"] == "local" and local["localReason"] == "boat did not start" and local["exitCode"] == 3
    assert local["startedAt"] == "2026-11-18T10:00:00+00:00"  # no offset: UTC
    assert local["checks"] == [{"name": "sameTree", "mode": "log"}, {"name": "budget", "mode": "advise"}]
    assert not {"boatWhy", "steer", "shards"} & (set(local) | set(boat))
    assert boat["where"] == "boat" and boat["hosts"] == ["box-1", "box-2"]
    assert ssh["where"] == "ssh" and ssh["planHours"] == 0.5 and ssh["startedAt"] == "2026-11-18T12:00:00+02:00"


def test_the_digest_reads_the_adapters_output(tmp_path: Path):
    sys.path.insert(0, str(SCRIPTS))
    import run_usage
    from datetime import datetime, timezone

    r = _run(tmp_path, "--days", "1", "--repo", "me/r", broker=json.dumps(BROKER))
    assert r.returncode == 0, r.stderr
    tool = tmp_path / "usage"
    tool.write_text(f"#!/bin/sh\ncat <<'J'\n{r.stdout}J\n")
    tool.chmod(0o755)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:me/r.git"], check=True)
    since, until = datetime(2026, 11, 18, tzinfo=timezone.utc), datetime(2026, 11, 19, tzinfo=timezone.utc)
    out = "\n".join(run_usage.section({"AOS_TEST_USAGE_CMD": str(tool)}, repo, since, until, [], 10,
                                      lambda h, rows, a="": [str(h), *map(str, rows)]))  # fmt: skip
    assert "Runs: 3 (boat 1, ssh 1, local 1, advised 0); failed 1; remote runner did not start (exit 3) 1;" in out, out
    assert "Runs by host: box-1 1, box-2 1" in out and "boat did not start 1" in out and "sameTree 1" in out


@pytest.mark.parametrize(
    ("broker", "rc", "err"),
    [
        (None, 0, "test-broker is not on the PATH"),
        ("boom", 4, "test-broker usage exited 4: boom"),
        ("not json", 0, "test-broker usage printed no JSON"),
        ("[]", 0, "test-broker usage printed JSON that is not an object"),
    ],
)
def test_no_broker_or_a_failed_call_is_one_stderr_line_and_exit_1(tmp_path: Path, broker, rc, err):
    r = _run(tmp_path, "--days", "1", "--repo", "me/r", broker=broker, rc=rc)
    assert (r.returncode, r.stdout) == (1, "")
    assert r.stderr == f"test-broker-usage.py: {err}\n"


def test_another_format_is_refused(tmp_path: Path):
    r = _run(tmp_path, "--format", "other", "--days", "1", "--repo", "me/r", broker="{}")
    assert r.returncode == 2 and not (tmp_path / "broker.args").exists()

"""test-broker-usage.py passes test-broker's `test-broker-usage/2` reply through (#93, #110), with a fake test-broker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ADAPTER = SCRIPTS / "test-broker-usage.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from usage_v2_fixture import SECRETS, sample  # noqa: E402

BROKER = sample()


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


@pytest.mark.parametrize("fmt", [(), ("--format", "aos-test-usage")])
def test_the_adapter_passes_the_v2_reply_through_unchanged(tmp_path: Path, fmt):
    # #110: no field mapping; `--format aos-test-usage` is accepted and ignored, so a #93 config line still works.
    r = _run(tmp_path, "--runs", *fmt, "--days", "2", "--repo", "me/r", broker=json.dumps(BROKER))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "broker.args").read_text() == "usage --runs --json --days 2 --repo me/r\n"
    assert json.loads(r.stdout) == BROKER


def test_the_digest_reads_the_adapters_output_and_never_prints_an_account(tmp_path: Path):
    sys.path.insert(0, str(SCRIPTS))
    import run_usage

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
    assert "Runs: 5 (remote 3, local 1, advised 1); by provider: boat 2, provider-b 2; failed 2;" in out, out
    assert "remote runner did not start (exit 3) 1;" in out and "billed: boat 3.0 planHour." in out, out
    assert "Runs by host: host-1 2" in out and "remoteNotStarted 1" in out and "sameTree 1" in out, out
    # #110: an account label, a details value or the machine id never reaches the digest.
    for secret in SECRETS:
        assert secret not in out, secret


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

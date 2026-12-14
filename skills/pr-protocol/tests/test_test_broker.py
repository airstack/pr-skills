"""This repo runs its own tests through test-broker: `.test-broker.json` names the suites, and `scripts/test.sh`
goes through `test-broker run` or runs pytest directly. Upstream only: a target repo installs `.agents/skills/`
without them, so these tests skip there."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = next((p for p in Path(__file__).resolve().parents if (p / "pr-skills.json").is_file()), Path(__file__).parent)
WRAPPER = ROOT / "scripts" / "test.sh"
CONFIG = ROOT / ".test-broker.json"
REMOTE = ROOT / ".test-broker" / "remote.sh"
pytestmark = pytest.mark.skipif(not WRAPPER.is_file(), reason="upstream only: no scripts/test.sh")

LEASE = ("TEST_BROKER_CPUS", "TEST_BROKER_LEASE", "TEST_BROKER_RESULT_FILE")


def test_the_config_has_a_heavy_full_suite_and_a_light_file_suite():
    cfg = json.loads(CONFIG.read_text())
    assert set(cfg) <= {"advice", "remote", "suites"}
    assert list(cfg["suites"]) == ["test", "test-file"]
    test, one = cfg["suites"]["test"], cfg["suites"]["test-file"]
    assert test["heavy"] is True and one["heavy"] is False
    for s in (test, one):
        local = s["local"]
        assert 1 <= local["minCpus"] <= local["cpus"] and local["memGb"] > 0
    # the advice must not send a refused `test` run round again; it names the light suite instead
    assert "scripts/test.sh test-file" in cfg["advice"] and "`scripts/test.sh test`" not in cfg["advice"]


def test_the_full_suite_runs_on_remote_shards_that_cover_every_skill_test_dir_once():
    cfg = json.loads(CONFIG.read_text())
    top = cfg["remote"]
    assert top["remoteScript"] == ".test-broker/remote.sh"
    # the script's own faults (89 no uv or git, 96 disk, …): never a code pytest or test-broker gives
    assert {89, 96} <= set(top["infraExitCodes"]) and not {0, 1, 2, 97, 98, 255} & set(top["infraExitCodes"])
    assert "remote" not in cfg["suites"]["test-file"]  # one file runs here
    shards = cfg["suites"]["test"]["remote"]["shards"]
    paths = []
    for shard in shards:
        assert 1 <= shard["units"] <= 4 and shard["args"][0] == "pytest"
        paths += shard["args"][1:]
    layout = json.loads((ROOT / "pr-skills.json").read_text())
    dirs = [str(d.relative_to(ROOT)) for key, pattern in (("skills", "pr-*/tests"), ("migrations", "*/tests"))
            for d in (ROOT / layout[key]).glob(pattern) if d.is_dir()]
    dirs.append("benchmarks/tests")
    assert dirs and sorted(paths) == sorted(dirs)  # each dir once: no dir left out, none run twice


def test_the_remote_script_is_executable_bash_that_parses():
    assert os.access(REMOTE, os.X_OK)
    p = subprocess.run(["bash", "-n", str(REMOTE)], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr


def test_the_remote_script_frees_disk_from_other_repos_before_it_gives_up(tmp_path):
    """Below the free-disk floor, remote.sh removes OTHER repos' clones and prunes uv's cache, then exits 96."""
    home, bin_dir, log = tmp_path / "home", tmp_path / "bin", tmp_path / "log"
    repos = home / "cib" / "repos"
    for name in ("me__app", "other__old"):
        (repos / name / ".git").mkdir(parents=True)
        (home / "cib" / "0" / name).mkdir(parents=True)
    bin_dir.mkdir()
    for name, body in {
        "df": 'echo "Filesystem 1K-blocks Used Available Use% Mounted"; echo "fake 100 100 0 100% /"',
        "uv": f'echo "uv $*" >> {log}',
    }.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "CIB_REPO": "me/app", "CIB_SLOT": "1"}
    p = subprocess.run(["bash", str(REMOTE), "abc123", "setup"], env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 96, p.stdout + p.stderr
    assert not (repos / "other__old").exists() and not (home / "cib" / "0" / "other__old").exists()
    assert (repos / "me__app").is_dir() and (home / "cib" / "0" / "me__app").is_dir()  # its own repo stays
    assert "uv cache prune" in log.read_text()


def _fakes(tmp_path: Path) -> tuple[Path, Path]:
    """A `test-broker` and a `uv` that log their args and the lease's variables, then exit 0."""
    bin_dir, log = tmp_path / "bin", tmp_path / "log"
    bin_dir.mkdir()
    show = " ".join(f"{v}=${{{v}-unset}}" for v in LEASE)
    for name in ("test-broker", "uv"):
        (bin_dir / name).write_text(f'#!/usr/bin/env bash\necho "{name} $* | {show}" >> "{log}"\n')
        (bin_dir / name).chmod(0o755)
    return bin_dir, log


def _run(tmp_path, *args, **env):
    bin_dir, log = _fakes(tmp_path)
    base = {k: v for k, v in os.environ.items() if k not in ("CI", "TEST_BROKER_OFF", *LEASE)}
    base["PATH"] = f"{bin_dir}{os.pathsep}{base['PATH']}"
    p = subprocess.run(["bash", str(WRAPPER), *args], cwd=tmp_path, env={**base, **env}, capture_output=True,
                       text=True, timeout=30)  # fmt: skip
    return p, (log.read_text() if log.exists() else "")


def test_with_test_broker_on_the_path_the_wrapper_goes_through_it(tmp_path):
    p, log = _run(tmp_path, "test")
    assert p.returncode == 0, p.stderr
    assert log.startswith(f"test-broker run test -- {WRAPPER} --direct test |")


def test_the_direct_command_takes_the_lease_cpus_and_drops_the_lease_vars(tmp_path):
    p, log = _run(tmp_path, "--direct", "test", TEST_BROKER_CPUS="3", TEST_BROKER_LEASE="l1",
                  TEST_BROKER_RESULT_FILE="/x")  # fmt: skip
    assert p.returncode == 0, p.stderr
    assert log.startswith("uv run --no-project --python 3.13 ")
    assert " -n 3 " in log and '-m not consumer' in log and "skills/pr-protocol/tests" in log
    assert log.rstrip().endswith("| " + " ".join(f"{v}=unset" for v in LEASE))


@pytest.mark.parametrize("env", [{"CI": "1"}, {"TEST_BROKER_OFF": "1"}])
def test_ci_or_test_broker_off_runs_pytest_directly_with_n_auto(tmp_path, env):
    p, log = _run(tmp_path, "test-file", "skills/pr-protocol/tests/test_test_broker.py", "-k", "x", **env)
    assert p.returncode == 0, p.stderr
    assert log.startswith("uv run ") and "test-broker" not in log
    assert " -n auto " in log and log.split(" | ")[0].endswith("test_test_broker.py -k x")


@pytest.mark.parametrize("args", [["test-file"], ["test-file", "-k", "x"], ["test", "extra"], ["nope"], []])
def test_a_bad_call_exits_2_and_runs_nothing(tmp_path, args):
    p, log = _run(tmp_path, *args)
    assert p.returncode == 2 and log == ""

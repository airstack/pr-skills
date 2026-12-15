"""aos-skills-update.py adapter: diagnose and repair write access on the fleet adapter set (#220)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "scripts" / "aos-skills-update.py"
ENV = ".aos-pr-skills/config/pr-skills.env"
LOCK = ".aos-pr-skills/config/pr-skills.lock"
DIR = ".agents/skills/pr-protocol/scripts"
ADAPTER = f"{DIR}/pr-telemetry-fleet.py"
HELPER = f"{DIR}/aos_env.py"
FILES = {
    ".agents/skills/pr-protocol/SKILL.md": ("skill\n", False),
    ADAPTER: ("#!/usr/bin/env python3\nprint('adapter')\n", True),
    HELPER: ("VALUE = 1\n", False),
    f"{DIR}/run.sh": ("#!/bin/sh\n", True),
}


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                         cwd=cwd, check=True, capture_output=True, text=True, umask=0o002)  # fmt: skip
    return out.stdout.strip()


def run(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(TOOL), *args], cwd=repo, capture_output=True, text=True, timeout=60,
                          umask=0o002)  # fmt: skip


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_SKILLS_LOCK", "AOS_SKILLS_UPSTREAM", "AOS_SKILLS_LOCAL_EDITS"):
        monkeypatch.delenv(k, raising=False)
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "main")
    for rel, (text, exe) in FILES.items():
        p = up / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(0o755 if exe else 0o644)
    git(up, "add", "-A")
    git(up, "commit", "-q", "-m", "v0.1.0")
    git(up, "tag", "v0.1.0")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / ENV).parent.mkdir(parents=True)
    (repo / ENV).write_text(f'AOS_SKILLS_UPSTREAM="{up}"\n')
    p = run(repo, "merge", "v0.1.0")  # under umask 002 the new directories are 775
    assert p.returncode == 0, p.stdout + p.stderr
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "install")
    return repo


def adapter_lines(p, prefix="ADAPTER|"):
    return [ln for ln in p.stdout.splitlines() if ln.startswith(prefix)]


def snapshot(repo: Path) -> dict[str, int]:
    root = repo / DIR
    return {p.name: mode(p) for p in [root, *root.iterdir()]}


def test_permissive_umask_checkout_is_diagnosed_and_repaired_once(repo):
    (repo / HELPER).unlink()
    git(repo, "checkout", "--", HELPER)  # Git recreates it with the umask: 664
    assert mode(repo / DIR) == 0o775 and mode(repo / HELPER) == 0o664
    (repo / ADAPTER).chmod(0o775)
    before = snapshot(repo)

    p = run(repo, "adapter")
    assert p.returncode == 1, p.stdout + p.stderr
    assert adapter_lines(p) == [f"ADAPTER|mode|{DIR}|775", f"ADAPTER|mode|{HELPER}|664", f"ADAPTER|mode|{ADAPTER}|775"]
    assert "DONE|adapter state=unsafe paths=3" in p.stdout
    assert snapshot(repo) == before  # the diagnosis changes nothing

    p = run(repo, "adapter", "--repair")
    assert p.returncode == 0, p.stdout + p.stderr
    assert adapter_lines(p) == [
        f"ADAPTER|mode|{DIR}|775",
        f"ADAPTER|mode|{HELPER}|664",
        f"ADAPTER|mode|{ADAPTER}|775",
        f"ADAPTER|repaired|{DIR}|775|755",
        f"ADAPTER|repaired|{HELPER}|664|644",
        f"ADAPTER|repaired|{ADAPTER}|775|755",
    ]
    assert "DONE|adapter state=repaired paths=3" in p.stdout
    assert mode(repo / DIR) == 0o755 and mode(repo / ADAPTER) == 0o755 and mode(repo / HELPER) == 0o644
    assert mode(repo / f"{DIR}/run.sh") == before["run.sh"]  # only the direct *.py files and the directory
    assert git(repo, "status", "--porcelain") == ""

    for args in (("adapter", "--repair"), ("adapter",)):
        p = run(repo, *args)
        assert p.returncode == 0, p.stdout + p.stderr
        assert adapter_lines(p) == [] and "DONE|adapter state=ok paths=3" in p.stdout


def test_check_never_changes_a_mode(repo):
    (repo / HELPER).chmod(0o664)
    before = snapshot(repo)
    p = run(repo, "check")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "ADAPTER|" not in p.stdout
    assert snapshot(repo) == before


def extra(repo):
    (repo / f"{DIR}/extra.py").write_text("x = 1\n")
    return f"ADAPTER|refused|unexpected|{DIR}/extra.py"


def odd_name(repo):
    (repo / f"{DIR}/a|b\nDONE.py").write_text("x = 1\n")
    return f"ADAPTER|refused|unexpected|{DIR}/?"


def edited(repo):
    (repo / HELPER).write_text("VALUE = 2\n")
    return f"ADAPTER|refused|changed|{HELPER}"


def symlinked(repo):
    target = repo.parent / "outside.py"
    target.write_text("VALUE = 1\n")
    (repo / HELPER).unlink()
    (repo / HELPER).symlink_to(target)
    return f"ADAPTER|refused|link|{HELPER}"


def hardlinked(repo):
    os.link(repo / HELPER, repo.parent / "second-name.py")
    return f"ADAPTER|refused|hardlink|{HELPER}"


def missing(repo):
    (repo / HELPER).unlink()
    return f"ADAPTER|refused|missing|{HELPER}"


def ancestor(repo):
    moved = repo.parent / "moved-protocol"
    shutil.move(repo / ".agents/skills/pr-protocol", moved)
    (repo / ".agents/skills/pr-protocol").symlink_to(moved)
    return "ADAPTER|refused|link|.agents/skills/pr-protocol"


def relocked(repo):
    """The file matches the lock, but the lock no longer matches the release."""
    data = b"VALUE = 3\n"
    (repo / HELPER).write_bytes(data)
    blob = git(repo, "hash-object", HELPER)
    text = (repo / LOCK).read_text().splitlines(keepends=True)
    (repo / LOCK).write_text("".join(f"file {blob} {HELPER}\n" if ln.endswith(f" {HELPER}\n") else ln for ln in text))
    return f"ADAPTER|refused|release|{DIR}"


@pytest.mark.parametrize("defect", [extra, odd_name, edited, symlinked, hardlinked, missing, ancestor, relocked])
def test_a_refusal_repairs_nothing(repo, defect):
    real = (repo / DIR).resolve()
    real.chmod(0o777)
    (real / ADAPTER.rpartition("/")[2]).chmod(0o777)
    want = defect(repo)
    before = {p.name: mode(p) for p in [real, *real.iterdir()]}

    p = run(repo, "adapter", "--repair")
    assert p.returncode == 1, p.stdout + p.stderr
    assert want in adapter_lines(p)
    assert not adapter_lines(p, "ADAPTER|repaired|")
    assert "DONE|adapter state=refused" in p.stdout
    assert {p.name: mode(p) for p in [real, *real.iterdir()]} == before


def test_without_a_lock_it_is_an_error(repo):
    (repo / LOCK).unlink()
    p = run(repo, "adapter", "--repair")
    assert p.returncode == 2 and "ERROR|no-lock|" in p.stdout


def test_another_owner_refuses_repair_before_any_mode_change(repo):
    before = snapshot(repo)
    # Simulate a caller other than the checkout owner without changing real file ownership.
    script = """
import os, runpy, sys
uid = os.getuid()
os.getuid = lambda: uid + 1
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    p = subprocess.run(
        [sys.executable, "-c", script, str(TOOL), "adapter", "--repair"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert p.returncode == 1, p.stdout + p.stderr
    for path in (DIR, HELPER, ADAPTER):
        assert f"ADAPTER|refused|owner|{path}" in p.stdout.splitlines()
    assert snapshot(repo) == before

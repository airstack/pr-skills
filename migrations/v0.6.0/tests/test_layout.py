"""Exercise the tagged 0.5.1 client and the candidate in disposable repositories."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "pr-skills.json").is_file())
LAYOUT = json.loads((ROOT / "pr-skills.json").read_text())
SOURCE = ROOT / LAYOUT["skills"]
INSTALLED = Path(".agents/skills")
TOOL = Path("pr-protocol/scripts/aos-skills-update.py")
LOCK = Path(".aos-pr-skills/config/pr-skills.lock")


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.org", *args], cwd=repo
    )


def tag(up, name):
    git(up, "add", "-A")
    git(up, "commit", "-qm", name)
    git(up, "tag", name)


@pytest.fixture
def repos(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith(("AOS_", "GIT_CONFIG_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    up, repo = tmp_path / "up", tmp_path / "repo"
    for directory in [up, repo]:
        directory.mkdir()
        git(directory, "init", "-q")
    monkeypatch.setenv("AOS_SKILLS_UPSTREAM", up.as_uri())
    monkeypatch.setenv("AOS_DIR", str(tmp_path / "state"))
    return up, repo


def call(repo, tool, *args, rc=0):
    r = subprocess.run([sys.executable, tool, *args], cwd=repo, text=True, capture_output=True, timeout=90)
    assert r.returncode == rc, r.stdout + r.stderr
    return r.stdout


def candidate(up):
    for key in ["skills", "migrations"]:
        assert Path(call(up, ROOT / "scripts/layout.py", key).strip()) == ROOT / LAYOUT[key]
    for name in ["pr-skills.json", "CHANGELOG.md", "MIGRATION.md"]:
        shutil.copy2(ROOT / name, up / name)
    (up / LAYOUT["migrations"] / "v0.6.0").mkdir(parents=True)
    shutil.copy2(Path(__file__).parents[1] / "README.md", up / LAYOUT["migrations"] / "v0.6.0/README.md")
    shutil.copytree(
        SOURCE, up / LAYOUT["skills"], ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")
    )
    dev = up / INSTALLED / "pr-dev/SKILL.md"
    dev.parent.mkdir(parents=True)
    dev.write_text("private developer skill")
    tag(up, "v0.6.0")


def test_real_legacy_client_stops_and_bootstrap_keeps_consumer_files(repos):
    up, repo = repos
    if subprocess.run(["git", "rev-parse", "--verify", "v0.5.1^{commit}"], cwd=ROOT, capture_output=True).returncode:
        pytest.skip("shallow clone without v0.5.1")
    subprocess.run(["tar", "xf", "-"], input=git(ROOT, "archive", "v0.5.1", str(INSTALLED)), cwd=up, check=True)
    tag(up, "v0.5.1")
    call(repo, up / INSTALLED / TOOL, "merge", "v0.5.1")
    for line in (repo / LOCK).read_text().splitlines():
        if line.startswith("token "):
            doc = repo / line.split(" ", 2)[2]
            doc.parent.mkdir(parents=True, exist_ok=True)
            doc.touch()
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "baseline")
    shutil.rmtree(up / INSTALLED)
    candidate(up)
    local = repo / INSTALLED / "pr-implementer/SKILL.md"
    local.write_text(local.read_text() + "\nConsumer edit.\n")
    before = (repo / LOCK).read_bytes()
    for cmd in ["run", "merge"]:
        assert "TRANSITION|required|v0.6.0" in call(repo, repo / INSTALLED / TOOL, cmd, "v0.6.0", rc=1)
        assert (repo / LOCK).read_bytes() == before and local.is_file()
    assert "RESULT|ok" in call(repo, SOURCE / TOOL, "run", "v0.6.0")
    assert "tag v0.6.0" in (repo / LOCK).read_text()
    assert local.read_text().endswith("Consumer edit.\n")
    assert (repo / INSTALLED / TOOL).read_bytes() == (SOURCE / TOOL).read_bytes()
    assert not (repo / INSTALLED / "pr-dev").exists()
    assert not (repo / "pr-skills.json").exists() and not (repo / LAYOUT["migrations"]).exists()


def test_fresh_install_then_move_both_roots_and_find_intermediate_transition(repos):
    up, repo = repos
    candidate(up)
    call(repo, SOURCE / TOOL, "merge", "v0.6.0")
    assert not (repo / INSTALLED / "pr-dev").exists()
    new = dict(schema=1, skills="dist/bundle", migrations="steps")
    (up / "dist").mkdir()
    for key in ("skills", "migrations"):
        (up / LAYOUT[key]).rename(up / new[key])
    (up / "pr-skills.json").write_text(json.dumps(new))
    (up / "steps/v0.7.0").mkdir()
    (up / "steps/v0.7.0/README.md").write_text("requires preparation")
    tag(up, "v0.7.0")
    (up / "steps").rename(up / "later")
    (up / "pr-skills.json").write_text(json.dumps(dict(new, migrations="later")))
    tag(up, "v0.8.0")
    tool = repo / INSTALLED / TOOL
    assert "v0.7.0/steps/v0.7.0/README.md" in call(repo, tool, "run", "v0.8.0", rc=1)
    assert "writes=0" in call(repo, tool, "preview", "v0.8.0")
    assert "tag v0.6.0" in (repo / LOCK).read_text()


@pytest.mark.parametrize(
    "override",
    [
        None,
        {"schema": 2},
        {"skills": ".agents/skills"},
        {"skills": "../skills"},
        {"migrations": "missing"},
        {"skills": "migrations"},
        {"skills": "empty"},
    ],
)
def test_invalid_layout_never_replaces_installed_files(repos, override):
    up, repo = repos
    (up / INSTALLED).mkdir(parents=True)
    sentinel = INSTALLED / "pr-example/SKILL.md"
    (up / sentinel).parent.mkdir()
    (up / sentinel).write_text("original")
    tag(up, "v0.5.1")
    call(repo, SOURCE / TOOL, "merge", "v0.5.1")
    before = (repo / LOCK).read_bytes()
    for folder in ("skills", "migrations", "empty"):
        (up / folder).mkdir()
        (up / folder / "README.md").write_text("placeholder")
    if override is not None:
        (up / "pr-skills.json").write_text(json.dumps(dict(LAYOUT, **override)))
    tag(up, "v0.6.0")
    call(repo, SOURCE / TOOL, "merge", "v0.6.0", rc=2)
    assert before == (repo / LOCK).read_bytes()
    assert (repo / sentinel).read_text() == "original"

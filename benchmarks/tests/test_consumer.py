"""Install trusted snapshots only in disposable local repositories."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from consumer import consumer, ROOT


@pytest.mark.parametrize("ref", ["v0.5.1", "HEAD"])
def test_disposable_consumer(ref, monkeypatch, tmp_path):
    result = subprocess.run(["git", "rev-parse", "--verify", ref + "^{commit}"], cwd=ROOT, text=True, capture_output=True)
    if result.returncode and ref != "HEAD":
        pytest.skip("broker snapshots may omit historical tags")
    result.check_returncode()
    sha = result.stdout.strip()
    sentinel = tmp_path / "called"
    monkeypatch.setenv("AOS_SKILLS_VERIFY_CMD", f"touch {sentinel}")
    with pytest.raises(RuntimeError, match="cancel"):
        with consumer(sha) as repo:
            assert (repo / ".claude/skills").resolve() == repo / ".agents/skills"
            assert (repo / ".agents/skills/pr-work-on-issue/SKILL.md").is_file()
            assert not (repo / ".agents/skills/writing-skills").exists()
            assert not subprocess.check_output(["git", "remote"], cwd=repo)
            assert not subprocess.check_output(["git", "status", "--porcelain"], cwd=repo)
            lock = (repo / ".aos-pr-skills/config/pr-skills.lock").read_text()
            assert str(repo.parent) not in lock and "commit " + sha in lock
            assert not sentinel.exists()
            raise RuntimeError("cancel")
    assert not repo.exists()


def test_refuses_mutable_ref():
    with pytest.raises(ValueError, match="pinned"):
        with consumer("HEAD"):
            pytest.fail("unpinned checkout")

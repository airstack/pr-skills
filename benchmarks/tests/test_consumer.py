"""Install trusted snapshots only in disposable local repositories."""
import subprocess
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from consumer import consumer, ROOT


@pytest.mark.parametrize("ref",["v0.5.1","HEAD"])
def test_disposable_consumer(ref):
    sha = subprocess.check_output(["git","rev-parse",ref+"^{commit}"],cwd=ROOT,text=True).strip()
    try:
        with consumer(sha) as repo:
            assert (repo/".claude/skills").resolve()==repo/".agents/skills"
            assert (repo/".agents/skills/pr-work-on-issue/SKILL.md").is_file()
            assert not (repo/".agents/skills/writing-skills").exists()
            assert not subprocess.check_output(["git","remote"],cwd=repo)
    except subprocess.CalledProcessError as error:
        pytest.fail(str((error.stdout,error.stderr))[-1000:])
    assert not repo.exists()

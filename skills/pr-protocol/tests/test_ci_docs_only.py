"""`.github/scripts/ci-docs-only.sh`: CI skips lint and tests on a PR that changes only docs/. Upstream only: a
target repo installs `.agents/skills/` without `.github/`, so these tests skip there."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = next((p for p in Path(__file__).resolve().parents if (p / "pr-skills.json").is_file()), Path(__file__).parent)
SCRIPT = ROOT / ".github" / "scripts" / "ci-docs-only.sh"
CI = ROOT / ".github" / "workflows" / "ci.yml"
pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="upstream only: no .github/scripts/ci-docs-only.sh")


def scope(*files: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT)], input="".join(f + "\n" for f in files), capture_output=True,
                          text=True, timeout=30)  # fmt: skip


def test_docs_only_skips():
    p = scope("docs/specs/2026-12-10-token-efficiency-batch-1.md", "docs/specs/new.md")
    assert p.returncode == 0 and "docs only" in p.stdout


@pytest.mark.parametrize(
    "files",
    [
        ("docs/specs/new.md", ".agents/skills/pr-protocol/SKILL.md"),
        ("README.md",),
        ("CHANGELOG.md",),
        (".github/workflows/ci.yml",),
        ("docs/specs/2026-12-09-repo-config-and-runtime-layers.md",),
        (),
    ],
)
def test_anything_else_runs_ci(files):
    assert scope(*files).returncode == 1


def test_every_doc_a_test_reads_runs_ci():
    # A test that reads a docs/ file makes that file code for CI.
    tests = Path(__file__).parent.parent.parent
    read = set()
    for t in (t for t in tests.glob("pr-*/tests/*.py") if t.name != Path(__file__).name):
        read |= {m for m in re.findall(r"[\"'](docs/specs/[^\"']+\.md)[\"']", t.read_text(encoding="utf-8"))}
    assert read
    for doc in read:
        assert scope(doc).returncode == 1, doc


def test_ci_skips_drafts_and_starts_on_ready():
    text = CI.read_text(encoding="utf-8")
    assert "ready_for_review" in text and "!github.event.pull_request.draft" in text
    assert ".github/scripts/ci-docs-only.sh" in text

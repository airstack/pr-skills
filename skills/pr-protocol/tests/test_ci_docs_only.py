"""`.github/scripts/ci-docs-only.sh`: CI skips lint and tests on a PR that changes only documentation. Upstream only: a
target repo installs `.agents/skills/` without `.github/`, so these tests skip there."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = next((p for p in Path(__file__).resolve().parents if (p / "pr-skills.json").is_file()), Path(__file__).parent)
SCRIPT = ROOT / ".github" / "scripts" / "ci-docs-only.sh"
CI = ROOT / ".github" / "workflows" / "ci.yml"
pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="upstream only: no .github/scripts/ci-docs-only.sh")


def scope(*files: str, output=None) -> subprocess.CompletedProcess:
    args = ["bash", str(SCRIPT)]
    if output:
        args.append(str(output))
    return subprocess.run(args, input="".join(f + "\n" for f in files), capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("files", [
    ("docs/DEVELOPMENT.md",),
    ("docs/specs/2026-12-09-repo-config-and-runtime-layers.md", "docs/new.md"),
    ("docs/images/example.png",),
    ("CHANGELOG.md",),
    ("MIGRATION.md",),
    ("LICENSE",),
    ("CLAUDE.md",),
    ("CHANGELOG.md", "MIGRATION.md", "docs/new.md"),
])
def test_docs_only_skips(tmp_path, files):
    output = tmp_path / "outputs"
    assert scope(*files, output=output).returncode == 0
    assert output.read_text() == "guides=false\n"


@pytest.mark.parametrize("guide", ["README.md", "AGENTS.md", "CONTRIBUTING.md"])
def test_root_guides_only_run_focused_checks(tmp_path, guide):
    output = tmp_path / "outputs"
    assert scope(guide, "docs/new.md", "CHANGELOG.md", output=output).returncode == 0
    assert output.read_text() == "guides=true\n"


@pytest.mark.parametrize("files", [
    ("docs/specs/new.md", "skills/pr-protocol/SKILL.md"),
    ("README.md", "scripts/test.sh"),
    ("CHANGELOG.md", "pr-skills.json"),
    ("LICENSE", "skills/pr-protocol/SKILL.md"),
    ("other/CHANGELOG.md",),
    (".github/workflows/ci.yml",),
    ("docs-other/file.md",), (),
])
def test_anything_else_runs_ci(tmp_path, files):
    output = tmp_path / "outputs"
    assert scope(*files, output=output).returncode == 1
    assert not output.exists()


def test_ci_skips_drafts_and_starts_on_ready():
    text = CI.read_text(encoding="utf-8")
    assert "ready_for_review" in text and "!github.event.pull_request.draft" in text
    assert ".github/scripts/ci-docs-only.sh" in text

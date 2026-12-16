"""`.github/scripts/release-notes.sh` (#88): the release page text is the tag's CHANGELOG.md section, not the tag
message. Upstream only: a target repo installs `.agents/skills/` without `.github/`, so these tests skip there."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from test_aos_skills_update import git, write

ROOT = next((p for p in Path(__file__).resolve().parents if (p / "pr-skills.json").is_file()), Path(__file__).parent)
SCRIPT = ROOT / ".github" / "scripts" / "release-notes.sh"
pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="upstream only: no .github/scripts/release-notes.sh")

CHANGELOG = """# Changelog

## v0.2.0 — 2026-12-09
### Breaking
- Config moved. (#86)

## v0.1.0
- First tag.
"""


def notes(repo: Path, tag: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), tag, "acme/skills"], cwd=repo, capture_output=True, text=True,
                          timeout=60)  # fmt: skip


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, "CHANGELOG.md", CHANGELOG.split("## v0.2.0")[0] + "## v0.1.0\n- First tag.\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "tag", "-a", "v0.1.0", "-m", "v0.1.0: first")
    write(repo, "CHANGELOG.md", CHANGELOG)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "second")
    git(repo, "tag", "-a", "v0.2.0", "-m", "v0.2.0: the one-line summary")
    return repo


def test_the_notes_are_the_tags_changelog_section_then_the_commits(repo):
    p = notes(repo, "v0.2.0")
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("### Breaking\n- Config moved. (#86)\n\n## Commits since v0.1.0\n\n")
    assert re.search(r"^- [0-9a-f]+ second$", p.stdout, re.M)
    assert "First tag." not in p.stdout and "one-line summary" not in p.stdout
    assert p.stdout.rstrip().endswith("https://github.com/acme/skills/compare/v0.1.0...v0.2.0")


def test_a_heading_with_no_date_is_a_section_too(repo):
    p = notes(repo, "v0.1.0")
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("- First tag.\n\n## Commits\n")


def test_a_tag_with_no_section_fails(repo):
    write(repo, "CHANGELOG.md", CHANGELOG.replace("## v0.2.0 — 2026-12-09", "## v0.2.01"))
    git(repo, "commit", "-q", "-am", "third")
    git(repo, "tag", "-a", "v0.3.0", "-m", "v0.3.0: x")
    p = notes(repo, "v0.3.0")
    assert p.returncode == 1 and p.stdout == ""
    assert 'no "## v0.3.0" section' in p.stderr


def test_a_tag_with_no_changelog_fails(repo):
    (repo / "CHANGELOG.md").unlink()
    git(repo, "commit", "-q", "-am", "gone")
    git(repo, "tag", "-a", "v0.3.0", "-m", "v0.3.0: x")
    p = notes(repo, "v0.3.0")
    assert p.returncode == 1 and "has no CHANGELOG.md" in p.stderr


def test_a_lightweight_tag_fails(repo):
    git(repo, "tag", "v0.3.0")
    p = notes(repo, "v0.3.0")
    assert p.returncode == 1 and "not an annotated tag" in p.stderr


def changelog_tags(path: Path, pattern: str) -> list[str]:
    return re.findall(pattern, path.read_text(encoding="utf-8"), re.M)


def test_this_repos_changelog_and_migration_have_the_same_tags():
    # Each tag has one section in each file (docs/DEVELOPMENT.md, "Release").
    log = changelog_tags(ROOT / "CHANGELOG.md", r"^## (v\d+\.\d+\.\d+)(?: — (?:unreleased|\d{4}-\d{2}-\d{2}))?$")
    mig = changelog_tags(ROOT / "MIGRATION.md", r"^## (v\d+\.\d+\.\d+)$")
    assert log and log == mig


def retag(repo: Path, tag: str, changelog: str) -> None:
    write(repo, "CHANGELOG.md", changelog)
    git(repo, "commit", "-q", "-am", tag)
    git(repo, "tag", "-a", tag, "-m", f"{tag}: x")


def test_an_unreleased_heading_fails(repo):
    retag(repo, "v0.3.0", "# Changelog\n\n## v0.3.0 — unreleased\n- three\n\n" + CHANGELOG.split("\n", 2)[2])
    p = notes(repo, "v0.3.0")
    assert p.returncode == 1 and p.stdout == ""
    assert "still says unreleased" in p.stderr


def test_a_tag_is_not_a_prefix_of_a_longer_version(repo):
    # v0.2.1 must not take the v0.2.10 section; v0.2.0 must not take a v0.2.0-rc1 section.
    retag(repo, "v0.2.1", "# Changelog\n\n## v0.2.10 — 2027-01-01\n- ten\n\n## v0.2.1 — 2026-12-10\n- one\n")
    p = notes(repo, "v0.2.1")
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("- one\n\n## Commits since v0.2.0\n") and "- ten" not in p.stdout
    retag(repo, "v0.4.0", "# Changelog\n\n## v0.4.0-rc1 — 2027-01-01\n- rc\n")
    p = notes(repo, "v0.4.0")
    assert p.returncode == 1 and 'no "## v0.4.0" section' in p.stderr


def test_long_history_does_not_break_the_release_pipe(repo):
    history = CHANGELOG.split("\n", 2)[2] + "- old entry\n" * 100000
    retag(repo, "v0.3.0", "## v0.3.0 — 2026-12-15\n- new entry\n\n" + history)
    p = notes(repo, "v0.3.0")
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("- new entry\n\n## Commits since v0.2.0\n")
    assert "old entry" not in p.stdout

"""Rehearse the public tag path with a disposable upstream and a clean consumer."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aos.distribution.release import release
from scripts.package import SOURCE


class TaggedRelease(TestCase):
    def test_tag_omits_local_changes_and_notes_include_long_sections(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"
            )
        )
        source = home / "source"
        package = home / "package"
        for name in ["aos", "skills", "scripts"]:
            shutil.copytree(
                SOURCE / name,
                source / name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copyfile(SOURCE / name, source / name)

        def git(*args):
            subprocess.run(
                ["git", "-C", source, *args], check=True, capture_output=True
            )

        git("init", "-q")
        git("config", "user.name", "Release")
        git("config", "user.email", "test@example.invalid")
        (source / "CHANGELOG.md").write_text(
            "# Releases\n## v0.9.0 — 2026-12-17\nNew\n## v0.8.5\n" + "old\n" * 50000
        )
        (source / "skills/pr-director/SKILL.md").write_text(
            "Installed {{AOS_SKILLS_VERSION}}"
        )
        git("add", ".")
        git("commit", "-qm", "Fixture")
        git("tag", "-a", "v0.9.0", "-m", "Release")
        notes = subprocess.check_output(
            [SOURCE / ".github/scripts/release-notes.sh", "v0.9.0"],
            cwd=source,
            text=True,
        )
        self.assertIn("New", notes)
        self.assertNotIn("old", notes)
        (source / "skills/pr-merger/SKILL.md").write_text("local change")
        (source / "skills/pr-merger/untracked.md").touch()
        subprocess.run(
            [
                sys.executable,
                source / "scripts/candidate.py",
                package,
                "--tag",
                "v0.9.0",
            ],
            cwd=home,
            check=True,
            capture_output=True,
        )
        bundle = release(package)
        self.assertEqual(bundle.tag, "v0.9.0")
        self.assertNotIn(".agents/skills/pr-merger/untracked.md", bundle.files)
        self.assertEqual(
            bundle.files[".agents/skills/pr-merger/SKILL.md"][0],
            (SOURCE / "skills/pr-merger/SKILL.md")
            .read_bytes()
            .replace(b"{{AOS_CLI}}", b".aos/aos")
            .replace(b"{{AOS_SKILLS_VERSION}}", b"0.9.0"),
        )

        git("tag", "-a", "v0.9.0-rc.1", "-m", "Candidate")
        rc = home / "candidate"
        subprocess.run(
            [
                sys.executable,
                source / "scripts/candidate.py",
                rc,
                "--tag",
                "v0.9.0-rc.1",
            ],
            cwd=home,
            check=True,
            capture_output=True,
        )
        packaged = release(rc)
        self.assertEqual(packaged.tag, "v0.9.0-rc.1")
        self.assertEqual(
            packaged.files[".agents/skills/pr-director/SKILL.md"][0],
            b"Installed 0.9.0-rc.1",
        )

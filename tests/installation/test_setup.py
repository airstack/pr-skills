"""The installer runs against local packages and never creates or opens a fleet."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.distribution import publication
from aos.distribution.packaging import HOME, manifest, sha
from aos.distribution.release import LOCK, PIN, release
from scripts import package


class Setup(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.repo = base / "consumer"
        self.cache = base / "cache"
        self.candidate = base / "candidate"
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(self.cache),
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.pin = package.build(self.candidate)
        self.config = self.repo / HOME / "config/pr-skills.env"
        self.config.parent.mkdir(parents=True)
        self.config.write_text("# local\n")
        self.launcher = self.repo / HOME / "aos"
        self.skill = ".agents/skills/pr-merger/SKILL.md"

    def invoke(self, *args):
        result = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
            cli,
            ["--repo-root", str(self.repo), "--operator", *map(str, args)],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, 0, result.output)
        return json.loads(result.stdout)

    def installed(self, *args):
        return json.loads(
            subprocess.check_output(
                [self.launcher, "--raw-json", "--operator", "setup", *args],
                cwd=self.repo,
                text=True,
            )
        )

    def pair(self, tag):
        page = self.candidate / self.skill
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"role for {tag}\n")
        blob = subprocess.check_output(["git", "hash-object", page], text=True).strip()
        lock = self.candidate / LOCK
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(f"tag {tag}\nfile {blob} {self.skill}\n")

    def change_build(self):
        root = self.candidate / HOME
        script = root / "runtime/aos/__init__.py"
        script.write_text(script.read_text() + "\n# changed build\n")
        lock = root / "runtime.lock"
        files = json.loads(lock.read_bytes())["files"]
        lock.write_bytes(manifest({k: (root / k).read_bytes() for k in files}))
        (self.candidate / PIN).write_text(sha(lock.read_bytes()) + "\n")

    def test_installed_update_rollback_and_cache_reuse(self):
        self.pair("v0.9.0")
        paired = self.candidate.parent / "paired"
        package.build(paired, self.candidate)
        self.assertEqual(release(self.candidate).summary, release(paired).summary)
        args = ("setup", "init", "--from", paired)
        plan = self.invoke(*args)
        self.assertEqual(
            self.invoke("--dry-run", *args, "--apply", plan["digest"])["data"], plan
        )
        self.assertFalse(self.cache.exists())
        self.assertFalse((self.repo / ".git/aos-install").exists())
        self.invoke(*args, "--apply", plan["digest"])
        self.assertTrue(self.installed("doctor")["ready"])
        self.assertEqual(self.installed("version")["installed"]["runtime"], self.pin)
        self.assertFalse((self.repo / ".git/aos").exists())
        broken = self.repo / ".git/aos/state.sqlite"
        broken.parent.mkdir()
        broken.write_bytes(b"unavailable")
        self.pair("v0.9.1")
        self.change_build()
        args = ("update", "--from", self.candidate)
        approval = self.installed(*args)["digest"]
        self.installed(*args, "--apply", approval)
        self.assertEqual((self.repo / self.skill).read_text(), "role for v0.9.1\n")
        self.assertNotEqual(self.installed("version")["installed"]["runtime"], self.pin)
        rollback = self.installed("update", "--rollback")
        self.installed("update", "--rollback", "--apply", rollback["digest"])
        self.assertEqual(release(self.repo).runtime, self.pin)
        self.assertEqual((self.repo / self.skill).read_text(), "role for v0.9.0\n")
        self.assertEqual(self.config.read_text(), "# local\n")
        self.assertEqual(broken.read_bytes(), b"unavailable")
        self.assertEqual(len(list(self.cache.iterdir())), 2)

    def test_interrupted_rollback_resumes_in_the_same_direction(self):
        self.interrupt(rollback=True)

    def test_interrupted_switch_can_recover_without_candidate(self):
        self.interrupt(rollback=False)

    def interrupt(self, rollback):
        # The test above exercises real preparation. Here inject a power loss
        # after some tracked files changed but before publishing the selector.
        self.pair("v0.9.0")

        def apply(*args):
            digest = self.invoke("setup", *args)["digest"]
            self.invoke("setup", *args, "--apply", digest)

        self.enterContext(patch.object(publication, "check_routes"))
        self.enterContext(
            patch.object(
                publication,
                "prepare",
                side_effect=lambda path: (path / PIN).read_text().strip(),
            )
        )
        apply("init", "--from", self.candidate)
        self.pair("v0.9.1")
        self.change_build()
        if rollback:
            apply("update", "--from", self.candidate)
        save = publication._write

        def fail(temp, target, file):
            if target == self.repo / PIN:
                raise OSError("interrupted")
            save(temp, target, file)

        with (
            patch.object(publication, "_write", side_effect=fail),
            self.assertRaisesRegex(OSError, "interrupted"),
        ):
            if rollback:
                apply("update", "--rollback")
            else:
                apply("update", "--from", self.candidate)
        if not rollback:
            self.assertEqual((self.repo / PIN).read_text().strip(), self.pin)
        shutil.rmtree(self.candidate)
        apply("update", "--rollback")
        self.assertEqual(release(self.repo).tag, "v0.9.0")
        self.assertFalse((self.repo / ".git/aos-install/pending").exists())

    def test_reject_changed_approval_and_unowned_files(self):
        args = ("setup", "init", "--from", self.candidate)
        approval = self.invoke(*args)["digest"]
        self.pair("v0.9.1")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.invoke(*args, "--apply", approval)
        page = self.repo / self.skill
        page.parent.mkdir(parents=True)
        page.write_text("not managed\n")
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            self.invoke(*args)
        self.assertFalse(self.launcher.exists())
        self.assertEqual(page.read_text(), "not managed\n")
        (self.candidate / self.skill).write_text("tampered")
        with self.assertRaisesRegex(ValueError, "skill file mismatch"):
            self.invoke(*args)

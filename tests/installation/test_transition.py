"""Check paired upgrades from the released 0.8.5 tree, including both crash directions.

The tool targets v0.9.0 and its release candidates. It never imports a fleet."""

import os
import shutil
import sqlite3
import subprocess
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from aos.distribution.packaging import HOME, prepare
from aos.distribution.release import release
from aos.plugins.migration import inspect
from aos.plugins.migration.fence import Fence
from scripts import migrate_config
from scripts import transition as move
from scripts.candidate import candidate
from scripts.package import SOURCE
from scripts.rehearse import legacy_fixture
from tests.integration.test_migration import fixture


class Transition(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(root / "cache"),
                AOS_AGENT="",
                AOS_SEAT="",
                AOS_EXECUTION="",
                AOS_PR_SKILLS_ENV="",
                GIT_CONFIG_GLOBAL=os.devnull,
            )
        )
        self.repo = root / "consumer"
        self.package = root / "package"
        legacy_fixture(self.repo, SOURCE)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        candidate(self.package)

    def switch(self, **kwargs):
        return move.transition(self.repo, self.package, **kwargs)

    def test_legacy_state_requires_disjoint_installation_before_writes(self):
        state = self.repo / ".aos"
        state.mkdir()
        (state / "fleet.json").write_text("{}")
        old = move.legacy(self.repo)
        for layout in (".aos", ".aos/new"):
            with (
                self.subTest(layout=layout),
                patch.dict(os.environ, AOS_DIR=layout),
                self.assertRaisesRegex(ValueError, "choose a separate AOS_DIR"),
            ):
                self.switch()
        self.assertEqual(move.legacy(self.repo).id, old.id)
        self.assertEqual(list(state.iterdir()), [state / "fleet.json"])
        self.assertFalse((self.repo / ".git/aos-install").exists())

    def test_relocate_paused_store_before_fencing_for_default_install(self):
        pin = prepare(self.package)
        original = self.repo / ".aos"
        original.mkdir()
        fixture(original)
        with closing(sqlite3.connect(original / "inbox.sqlite3")) as db:
            db.executescript("""
                INSERT INTO message VALUES
                    (4,'fleet','*','pause','control',NULL,'lead','e-lead','t','Cutover',0);
                INSERT INTO current VALUES(4,1);
            """)
        old = self.repo / move.LEGACY_HOME
        shared = old / "config/pr-skills.env"
        local = old / "config/pr-skills.local.env"
        for path in (shared, local):
            path.write_text('AOS_DIR=".aos"\n')
        local.chmod(0o600)
        (old / ".gitignore").write_text("/state/\n/config/*.local.*\n")
        ignores = self.repo / ".gitignore"
        ignores.write_text("/.aos/\n")
        backup = shutil.copytree(original, self.repo.parent / "backup")
        digest = inspect(backup)["digest"]
        state = old / "state"
        state.mkdir()
        (state / "unrelated").write_text("preserve")
        saved = self.repo.parent / "saved"
        state.rename(saved)
        original.rename(state)
        for path in (shared, local):
            path.write_text('AOS_DIR=".aos-pr-skills/state"\n')
        ignores.write_text("/.aos/reports/\n")
        self.assertEqual(inspect(state)["digest"], digest)
        with self.assertRaisesRegex(ValueError, "stage the migration fence"):
            self.switch()
        common = self.repo / ".git"
        fence = Fence(state, backup, common / "aos", digest, pin, common=common)
        fence.prepare(receivers_stopped=True)

        def distribution(rollback):
            args = {"backup": backup, "expect": digest, "rollback": rollback}
            self.switch(**args, apply=self.switch(**args)["digest"])

        def config(rollback):
            plan = migrate_config.migrate(self.repo, rollback=rollback)
            migrate_config.migrate(self.repo, rollback=rollback, apply=plan["digest"])

        distribution(False)
        config(False)
        self.assertEqual(release(self.repo).id, release(self.package).id)
        paths = [
            ".aos-pr-skills/state/fleet.json",
            ".aos/config/config.local.jsonc",
            ".aos/reports/example",
            ".aos/aos",
            ".aos/config/config.jsonc",
            ".aos/runtime.sha256",
        ]
        ignored = subprocess.check_output(
            ["git", "check-ignore", *paths], cwd=self.repo, text=True
        )
        self.assertEqual(ignored.splitlines(), paths[:3])
        config(True)
        distribution(True)
        fence.rollback()
        self.assertEqual(inspect(state)["digest"], digest)
        if original.exists():
            self.assertFalse(any(p.is_file() for p in original.rglob("*")))
            original.rename(self.repo.parent / "empty-install")
        ignores.write_text("/.aos/\n")
        state.rename(original)
        saved.rename(state)
        for path in (shared, local):
            self.assertEqual(path.read_text(), 'AOS_DIR=".aos-pr-skills/state"\n')
            path.write_text('AOS_DIR=".aos"\n')
        self.assertEqual(inspect(original)["digest"], digest)
        self.assertEqual((state / "unrelated").read_text(), "preserve")

    def test_changed_or_unmanaged_paths_and_stores_stop_before_writes(self):
        lock = self.repo / move.LOCK
        saved = lock.read_bytes()
        launcher = self.repo / move.LEGACY_HOME / "aos"
        expected = launcher.read_bytes()
        launcher.write_text("local override")
        with self.assertRaisesRegex(ValueError, "changed legacy file"):
            self.switch()
        launcher.write_bytes(expected)
        lock.write_bytes(saved + b"patch .agents/skills/pr-owner/SKILL.md local\n")
        with self.assertRaisesRegex(ValueError, "patches"):
            self.switch()
        lock.write_bytes(saved)
        collision = self.repo / HOME / "runtime.lock"
        collision.parent.mkdir()
        collision.write_text("local")
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            self.switch()
        self.assertEqual(collision.read_text(), "local")
        collision.unlink()
        state = self.repo / move.LEGACY_HOME / "state/fleet.json"
        state.parent.mkdir()
        state.write_text("{}")
        with self.assertRaisesRegex(ValueError, "stage the migration fence"):
            self.switch()
        self.assertEqual(lock.read_bytes(), saved)
        self.assertFalse((self.repo / ".git/aos-install").exists())

    def test_interrupted_install_and_rollback_keep_custom_files_and_direction(self):
        prepare(self.package)
        previous = move.legacy(self.repo)
        custom = self.repo / ".agents/skills/pr-owner/custom.md"
        custom.write_text("retain")
        env = self.repo / move.LEGACY_HOME / "config/pr-skills.env"
        env.write_text("# custom")
        publish = move._publish

        def interrupt(root, tmp, changes):
            publish(root, tmp, changes[:8])
            raise OSError("simulated interruption")

        for rollback in [False, True]:
            start = self.switch(rollback=rollback)
            with (
                patch.object(move, "_publish", interrupt),
                self.assertRaisesRegex(OSError, "simulated"),
            ):
                self.switch(rollback=rollback, apply=start["digest"])
            if rollback:
                with self.assertRaisesRegex(ValueError, "interrupted --rollback"):
                    self.switch()
            plan = self.switch(rollback=rollback)
            self.assertTrue(plan["interrupted"])
            self.assertNotEqual(plan["digest"], start["digest"])
            self.switch(rollback=rollback, apply=plan["digest"])
            self.assertEqual(custom.read_text(), "retain")
            self.assertEqual(env.read_text(), "# custom")
            self.assertFalse((self.repo / ".git/aos-install/pending").exists())
            if rollback:
                self.assertEqual(move.legacy(self.repo).files, previous.files)
            else:
                self.assertEqual(release(self.repo).id, release(self.package).id)
        self.assertFalse(self.switch()["interrupted"])

    def test_earlier_releases_update_to_the_baseline_first(self):
        lock = self.repo / move.LOCK
        saved = lock.read_bytes()
        for tag in (b"v0.8.4", b"v0.7.2"):
            lock.write_bytes(saved.replace(b"tag v0.8.5", b"tag " + tag))
            with self.assertRaisesRegex(ValueError, "update to v0.8.5 first"):
                self.switch()
        lock.write_bytes(saved.replace(b"tag v0.8.5", b"tag v0.9.0-rc.11"))
        with self.assertRaisesRegex(ValueError, "expected the released v0.8.5"):
            self.switch()

    def test_only_the_paired_v0_9_0_release_and_its_candidates_install(self):
        for tag in ("v0.9.1", "v0.9.0-rc.0", "v0.9.0-rc", "v0.10.0", None):
            with (
                patch.object(move, "release", return_value=SimpleNamespace(tag=tag)),
                self.assertRaisesRegex(ValueError, "paired v0.9.0 release"),
            ):
                self.switch()
        self.assertFalse((self.repo / ".git/aos-install").exists())

    def test_candidate_replaces_the_baseline_and_rolls_back_without_a_fleet(self):
        rc = self.package.parent / "rc"
        candidate(rc, tag="v0.9.0-rc.12")
        prepare(rc)
        previous = move.legacy(self.repo)
        custom = self.repo / ".agents/skills/pr-owner/custom.md"
        custom.write_text("retain")
        plan = move.transition(self.repo, rc)
        self.assertFalse(plan["applied"])
        self.assertTrue(move.transition(self.repo, rc, apply=plan["digest"])["applied"])
        self.assertEqual(release(self.repo).tag, "v0.9.0-rc.12")
        self.assertFalse((self.repo / ".aos-pr-skills/state").exists())
        journal = self.repo / ".git/aos-install/config-transition"
        journal.touch()
        with self.assertRaisesRegex(ValueError, "restore configuration"):
            move.transition(self.repo, rc, rollback=True)
        journal.unlink()
        undo = move.transition(self.repo, rc, rollback=True)
        move.transition(self.repo, rc, rollback=True, apply=undo["digest"])
        self.assertEqual(move.legacy(self.repo).files, previous.files)
        self.assertEqual(custom.read_text(), "retain")
        runtime = self.repo / HOME / "runtime"
        self.assertEqual([x for x in runtime.rglob("*") if not x.is_dir()], [])
        self.assertFalse((self.repo / HOME / "runtime.sha256").exists())

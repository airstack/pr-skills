"""A paused transition is the only entry point to settings conversion."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import migrate_config as tool


class Migration(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.home = self.root / ".git/aos-install"
        self.home.mkdir(mode=0o700)
        (self.home / "lock").touch()
        (self.home / "legacy-transition").write_text(
            '{"action":"transition","candidate":"123"}'
        )
        self.enterContext(
            patch.object(tool, "release", return_value=SimpleNamespace(id="123"))
        )
        self.old = self.root / tool.OLD / "config"
        self.old.mkdir(parents=True)
        self.new = self.root / ".aos/config"
        self.new.mkdir(parents=True)
        (self.old / "pr-skills.json").write_text(
            '{"schema":1,"aos":{"path":"runtime"},"plugins":[]}'
        )
        (self.old / "pr-skills.env").write_text(
            'AOS_BASE_BRANCH="main"\nAOS_TAG_MODEL_FIELDS=""\nAOS_TAG_CONTRIBUTORS="no"\n'
        )
        self.local = self.old / "pr-skills.local.env"
        self.local.write_text('AOS_EVENT_TAG="sensitive-name"\n')
        self.local.chmod(0o600)
        self.policy = self.old.parent / "policy/review.md"
        self.policy.parent.mkdir()
        self.policy.write_text("review\n" * 16000)
        self.policy.chmod(0o751)

    def run_action(self, rollback=False):
        preview = tool.migrate(self.root, rollback=rollback)
        return tool.migrate(self.root, rollback=rollback, apply=preview["digest"])

    def test_preview_apply_rollback(self):
        preview = tool.migrate(self.root)
        self.assertNotIn("sensitive-name", json.dumps(preview))
        self.assertFalse((self.home / tool.JOURNAL).exists())
        self.assertFalse(list(self.new.iterdir()))
        self.assertTrue(self.run_action()["applied"])
        self.assertFalse(self.local.exists())
        config = json.loads((self.new / "config.jsonc").read_bytes())
        self.assertEqual(config["extensions"]["plugins"], [])
        self.assertEqual(config["signatures"], {"tagFields": [], "contributors": False})
        self.assertEqual(config["managed"]["environment"]["AOS_BASE_BRANCH"], "main")
        local = self.new / "config.local.jsonc"
        self.assertEqual(
            json.loads(local.read_bytes())["telemetry"]["eventTag"], "sensitive-name"
        )
        self.assertEqual(local.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.home / tool.JOURNAL).stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.run_action(True)["applied"])
        self.assertEqual(self.local.read_text(), 'AOS_EVENT_TAG="sensitive-name"\n')
        self.assertEqual(self.policy.stat().st_mode & 0o777, 0o751)
        self.assertFalse(list(self.new.iterdir()))

    def test_legacy_settings_and_generated_machine_fields(self):
        from aos.core.local_config import settings
        from aos.plugins.telemetry.projection import status

        shared = self.old / "pr-skills.env"
        machine = self.old / "config.local.json"
        retired = [
            "AOS_SKILLS_LOCAL_EDITS",
            "AOS_WORKTREE_HOOK",
            "AOS_PRIMARY_LINK_CHECK",
            "AOS_SETTLE_GUARD",
            "AOS_DONE_SETTLE",
            "AOS_DONE_PREFIX",
            "AOS_DONE_PRUNE",
            "AOS_MERGE_REAP",
            "AOS_PRUNE_WORKTREES_CMD",
            "AOS_WORKTREES_WARN_DIR",
            "AOS_WORKTREES_WARN_GIB",
            "AOS_PRUNE_DAYS",
            "AOS_TEST_USAGE_CMD",
            "AOS_EXPECT_CACHE_TTL",
            "AOS_DIGEST_STANDING_RULE",
        ]
        shared.write_text(
            "".join(f'{key}="obsolete"\n' for key in retired)
            + 'AOS_GENERATED_PATHS="generated/*"\nAOS_AUTO_COMPACT="on"\n'
            + 'AOS_REPOSITORY="shared/repo"\n'
        )
        self.local.write_text(
            'AOS_REPOSITORY="private/repo"\nAOS_FLEET_ID="private-id"\n'
            'AOS_TELEMETRY_BIN="private-bin"\n'
        )
        machine.write_text(
            '{"skills":"v0.8.5","seatHook":{"run":"private-hook"},"instances":{}}'
        )
        originals = {p: p.read_bytes() for p in (machine, shared, self.local)}
        preview = tool.migrate(self.root)
        for name in [
            *retired,
            "AOS_TELEMETRY_BIN",
            "config.local.json.skills",
            "config.local.json.seatHook",
        ]:
            self.assertIn("retired", preview["mapping"][name])
        result = tool.migrate(self.root, apply=preview["digest"])
        self.assertNotIn("private", json.dumps([preview, result]))
        body = (self.new / "config.jsonc").read_text()
        self.assertNotIn("obsolete", body)
        self.assertNotIn("private", body)
        self.assertEqual(json.loads(body)["repository"], "shared/repo")
        self.assertTrue(json.loads(body)["compaction"]["*"]["autoCompact"])
        local = json.loads((self.new / "config.local.jsonc").read_text())
        self.assertEqual(
            local,
            {
                "repository": "private/repo",
                "machine": {"fleetId": "private-id"},
                "instances": {},
            },
        )
        cfg = settings(self.root, self.root)
        self.assertEqual(
            status(self.root)["pins"],
            {"fleet": "private-id", "repository": "private/repo"},
        )
        self.assertEqual(cfg["AOS_GENERATED_PATHS"], "generated/*")
        self.run_action(True)
        for path, original in originals.items():
            self.assertEqual(path.read_bytes(), original)

    def test_explicit_compaction_wins_over_legacy_default(self):
        (self.old / "config.json").write_text(
            '{"compaction":{"*":{"autoCompact":false}}}'
        )
        (self.old / "pr-skills.env").write_text('AOS_AUTO_COMPACT="on"')
        self.assertIn("retired", self.run_action()["mapping"]["AOS_AUTO_COMPACT"])
        shared = json.loads((self.new / "config.jsonc").read_text())
        self.assertFalse(shared["compaction"]["*"]["autoCompact"])

    def test_legacy_exceptions_are_narrow(self):
        for name, body in [
            ("pr-skills.env", 'AOS_FLEET_ID="private"'),
            ("pr-skills.env", 'AOS_DONE_TYPO="private"'),
            ("pr-skills.local.env", 'AOS_WORKTREE_HOOK="private"'),
            ("pr-skills.local.env", 'AOS_AUTO_COMPACT="on"'),
            ("config.json", '{"skills":"private"}'),
            ("config.local.json", '{"skills":{"extra":"private"}}'),
            ("config.local.json", '{"seatHook":{"other":"private"}}'),
            ("config.local.json", '{"skills":"v0.8.5","unknown":"private"}'),
        ]:
            with self.subTest(name=name, body=body):
                path = self.old / name
                path.write_text(body)
                with self.assertRaises(ValueError) as error:
                    tool.migrate(self.root)
                self.assertNotIn("private", str(error.exception))
                path.unlink()

    def test_custom_path_and_collision(self):
        (self.root / ".aos.env").write_text("AOS_DIR=tools/custom")
        (self.new.parent / "fleet.json").write_text("fenced")
        self.run_action()
        self.assertTrue((self.root / "tools/custom/config/config.jsonc").exists())
        self.assertEqual((self.new.parent / "fleet.json").read_text(), "fenced")

    def test_watch_settings_are_typed(self):
        from aos.core.watcher.config import settings

        self.local.write_text('AOS_UNIFIED_WATCH="yes"\nAOS_WATCH_TIMEOUT="900"\n')
        self.run_action()
        watch = settings(self.root / ".git/aos")
        self.assertTrue(watch.enabled)
        self.assertEqual(watch.timeout, 900)

    def test_watch_conflict(self):
        self.local.write_text('AOS_WATCH_TIMEOUT="900"\n')
        (self.old / "config.local.json").write_text('{"watch":{"timeout":600}}')
        with self.assertRaisesRegex(ValueError, "conflict"):
            tool.migrate(self.root)

    def test_tracked_local_refused(self):
        for path in (self.local, self.new / "config.local.jsonc"):
            with self.subTest(path=path):
                path.touch()
                subprocess.run(["git", "-C", self.root, "add", "-f", path], check=True)
                with self.assertRaisesRegex(ValueError, "untrack"):
                    tool.migrate(self.root)
                subprocess.run(
                    ["git", "-C", self.root, "rm", "--cached", "-q", path], check=True
                )

    def test_stale_or_conflicting_inputs(self):
        approval = tool.migrate(self.root)["digest"]
        self.policy.write_text("edited")
        with self.assertRaisesRegex(ValueError, "stale"):
            tool.migrate(self.root, apply=approval)
        (self.new / "config.jsonc").write_text("{}")
        with self.assertRaisesRegex(ValueError, "conflict"):
            tool.migrate(self.root)

    def test_env_conflict_or_invalid_input(self):
        for text in [
            'AOS_SIGNATURE="bad"',
            'AOS_UNSUPPORTED_FAKE="x"',
            "export AOS_LOG_LEVEL=x",
            'AOS_EVENT_TAG="a"\nAOS_EVENT_TAG="b"',
        ]:
            self.local.write_text(text)
            with self.subTest(text=text), self.assertRaises(ValueError):
                tool.migrate(self.root)

    def test_interrupted_and_changed(self):
        original = tool.save

        def interrupt(path, *args):
            if path.name == "config.jsonc":
                raise OSError("interrupted")
            original(path, *args)

        with patch.object(tool, "save", interrupt), self.assertRaises(OSError):
            self.run_action()
        self.run_action()
        (self.new / "config.jsonc").write_text("manual edit")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.run_action(True)

    def test_invalid_manifest_or_link(self):
        manifest = self.old / "pr-skills.json"
        manifest.write_text('{"schema":1,"aos":{"path":"other"},"plugins":[]}')
        with self.assertRaisesRegex(ValueError, "manifest"):
            tool.migrate(self.root)
        manifest.unlink()
        manifest.symlink_to(self.policy)
        with self.assertRaisesRegex(ValueError, "linked"):
            tool.migrate(self.root)

    def test_damaged_backup_and_authority(self):
        self.run_action()
        (self.home / tool.JOURNAL).write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "damaged"):
            self.run_action(True)
        (self.home.parent / "aos").mkdir()
        with self.assertRaisesRegex(ValueError, "authority"):
            self.run_action(True)

    def test_ignored_artifact_cannot_become_public(self):
        (self.root / ".gitignore").write_text("/.aos-pr-skills/policy/review.md\n")
        with self.assertRaisesRegex(ValueError, "stay ignored"):
            self.run_action()
        self.assertTrue(self.policy.is_file())
        self.assertFalse((self.new.parent / "policy/review.md").exists())
        self.run_action(True)

    def test_reject_invalid_review_policy(self):
        (self.old / "config.json").write_text('{"review":{"unknown":true}}')
        with self.assertRaisesRegex(ValueError, "unknown"):
            tool.migrate(self.root)

    def test_reject_duplicate_destination(self):
        (self.old / "config.local.json").write_text(
            '{"telemetry":{"eventTag":"already-set"}}'
        )
        with self.assertRaisesRegex(ValueError, "conflict"):
            tool.migrate(self.root)

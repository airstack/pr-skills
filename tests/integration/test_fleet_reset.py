"""Disposable enrolled repositories only. No harness or forge access."""

import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.cli import cli
from aos.core.api import Refused
from aos.core.enrollment import host, initialize, inspect
from aos.core.reset import _exchange, lock
from aos.plugins import decode


class Reset(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.repo = base / "checkout"
        self.enterContext(
            patch.dict(
                os.environ,
                GIT_CONFIG_GLOBAL=os.devnull,
                AOS_HOST_FILE=str(base / "host"),
                AOS_SEAT="",
                AOS_EXECUTION="",
                AOS_HISTORY="",
            )
        )
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.root = self.repo / ".git/aos"
        host(create=True)
        self.old = initialize(self.root, "org/test", "node", registry(None), decode)
        self.command(
            "seat",
            "bind",
            "d",
            "--role",
            "director",
            "--identity",
            "lead",
            "--execution",
            "e1",
            "--route",
            "t3:x",
            "--routing-verified",
        )

    def command(self, *args, bound=False, expected=0):
        flags = ["--as", "d", "e1"] if bound else ["--operator"]
        r = CliRunner().invoke(
            cli,
            ["--repo-root", str(self.repo), "--raw-json", *flags, *args],
            catch_exceptions=False,
        )
        self.assertEqual(r.exit_code, expected, r.output[:500])
        return r.output

    def preview(self):
        return json.loads(self.command("fleet", "reset"))

    def apply(self, plan):
        return json.loads(
            self.command("fleet", "reset", "--apply", plan["digest"], "--stopped")
        )

    def test_private_backup_and_empty_replacement(self):
        (self.root / "watch.env").write_text("AOS_UNIFIED_WATCH=yes\n")
        (self.root / "events.sqlite").write_bytes(b"old history")
        original = self.root.stat().st_ino
        plan = self.preview()
        self.assertEqual(plan["active_seats"], 1)
        self.assertEqual(plan, self.preview())
        self.assertFalse(list(self.root.parent.glob("aos-backup-*")))
        self.command(
            "--dry-run", "fleet", "reset", "--apply", plan["digest"], "--stopped"
        )
        self.assertEqual(original, self.root.stat().st_ino)
        result = self.apply(plan)
        saved = Path(result["backup"])
        self.assertEqual(saved.stat().st_ino, original)
        self.assertEqual(saved.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual((saved / "events.sqlite").read_bytes(), b"old history")
        self.assertFalse((self.root / "events.sqlite").exists())
        self.assertEqual(
            (saved / "watch.env").read_bytes(), (self.root / "watch.env").read_bytes()
        )
        with closing(sqlite3.connect(saved / "state.sqlite")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM resource WHERE key='seat/d'"
                ).fetchone()[0],
                1,
            )
        self.assertEqual(inspect(self.root), ("org/test", "node"))
        self.assertEqual(result["previous"], self.old["fleet"])
        self.assertNotEqual(result["fleet"], result["previous"])
        self.assertEqual(self.preview()["active_seats"], 0)
        self.assertEqual(
            json.loads(self.command("fleet", "assignment", "admit", "director"))[
                "data"
            ]["action"],
            "start",
        )
        with self.assertRaisesRegex(Refused, "reset.preview_changed"):
            self.apply(plan)

    def test_requires_operator_confirmation_and_current_state(self):
        plan = self.preview()
        self.command("fleet", "reset", bound=True, expected=2)
        self.command("fleet", "reset", "--apply", plan["digest"], expected=2)
        self.command("fleet", "reset", "--stopped", expected=2)
        self.command("fleet", "hold", "maintenance")
        with self.assertRaisesRegex(Refused, "reset.preview_changed"):
            self.apply(plan)
        self.assertEqual(self.preview()["fleet"], self.old["fleet"])

    def test_busy_and_exchange_failure(self):
        plan = self.preview()
        (self.root / "owner.lock").touch()
        for path, reason in (
            (self.root.parent, "reset.busy"),
            (self.root, "reset.publisher_busy"),
            (self.root / "owner.lock", "reset.stop_watcher"),
        ):
            with (
                self.subTest(path=path),
                lock(path),
                self.assertRaisesRegex(Refused, reason),
            ):
                self.apply(plan)
        with (
            patch("aos.core.reset._exchange", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            self.apply(plan)
        self.assertEqual(self.preview(), plan)
        self.assertEqual(self.apply(plan)["previous"], self.old["fleet"])

    def test_lost_reply_and_restore_before_new_work(self):
        plan = self.preview()

        def lose_reply(root, backup):
            _exchange(root, backup)
            raise OSError("lost reply")

        with (
            patch("aos.core.reset._exchange", side_effect=lose_reply),
            self.assertRaisesRegex(OSError, "lost reply"),
        ):
            self.apply(plan)
        self.assertNotEqual(self.preview()["fleet"], plan["fleet"])
        with self.assertRaisesRegex(Refused, "reset.preview_changed"):
            self.apply(plan)
        (saved,) = self.root.parent.glob("aos-backup-*/aos")
        self.assertEqual((saved / "managed").read_text().strip(), plan["fleet"])
        self.root.rename(self.root.parent / "unused-fresh")
        saved.rename(self.root)
        self.assertEqual(self.preview(), plan)

    def test_linked_checkout_cannot_reset_shared_fleet(self):
        original = self.repo
        subprocess.run(
            [
                "git",
                "-C",
                original,
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-qm",
                "Empty",
                "--allow-empty",
            ],
            check=True,
        )
        self.repo = original.parent / "linked"
        subprocess.run(
            ["git", "-C", original, "worktree", "add", "-q", "--detach", self.repo],
            check=True,
        )
        self.assertIn("primary checkout", self.command("fleet", "reset", expected=2))

    def test_background_wait_keeps_reset_lock_across_exec(self):
        (self.root / "watch.env").write_text("AOS_UNIFIED_WATCH=yes\n")

        def exec_probe(*_):
            import click

            fd = click.get_current_context().find_root().meta["fleet_lock_fd"]
            self.assertTrue(os.get_inheritable(fd))
            self.assertTrue(os.path.samefile(fd, self.root.parent))

        with patch("os.execv", side_effect=exec_probe) as launch:
            self.command("watch", bound=True)
            launch.assert_called_once()

"""Offline attention, rearming and private local correspondence."""

import json
import os
import shlex
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from click.testing import CliRunner

from aos.forge import ForgeError
from aos.forge.facts import Repository
from aos.plugins.scoped import decisions, mail, report, watch
from aos.plugins.scoped.runtime import compose


def item(label, priority=1):
    return {"id": label, "summary": label, "next": "inspect", "priority": priority}


class ScopedWatch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.api = SimpleNamespace(
            client=SimpleNamespace(root=self.root),
            repository=Repository("example.org", "id", "org/repo", "main"),
        )
        for module in (mail, watch):
            self.enterContext(patch.object(module, "forge", return_value=self.api))
        self.view = self.enterContext(
            patch.object(watch, "_snapshot", return_value={"attention": [item("old")]})
        )
        self.cli = compose(self.root, watch.ACTIONS, loader=lambda *_: None)
        self.enterContext(
            patch.dict(os.environ, AOS_SESSION_ID="", AOS_PUBLIC_AGENT="reader")
        )
        self.clock = self.enterContext(patch.object(watch, "time"))
        self.now = 1000
        self.clock.time.side_effect = self.clock.monotonic.side_effect = lambda: (
            self.now
        )
        self.clock.sleep.side_effect = self.advance

    def advance(self, seconds):
        self.now += seconds

    def call(self, *args):
        result = CliRunner().invoke(self.cli, ["--json", *args])
        self.assertEqual(result.exit_code, 0, (result.exception, result.output))
        return json.loads(result.output)["data"]

    def test_lane_and_fleet_decisions_without_any_pr_wake_once(self):
        self.view.side_effect = report.snapshot
        records = []
        data = {
            "rows": [],
            "merged": [],
            "complete": True,
            "board": {"records": records},
        }
        with (
            patch.object(report.report_cache, "collect", return_value=data),
            patch.object(report, "time", return_value=1000),
        ):
            args = ["watch", "--lane", "app", "--timeout", "0"]
            for fields in (
                {"action": "assign", "lane": "app", "owner": "reader"},
                {"action": "handoff", "lane": "app", "owner": "next"},
                {
                    "action": "ruling",
                    "topic": "security",
                    "owner": "lead",
                    "default": "cold",
                },
            ):
                records.append(
                    decisions.prepare(
                        dict(fields, until=1050), records, 900, "director"
                    )
                )
                result = self.call(*args)
                self.assertEqual(len(result["attention"]), 1)
                self.assertEqual(result["attention"][0]["recipient"], fields["owner"])
                args = shlex.split(result["next"])[1:]
                self.assertFalse(self.call(*args)["attention"])
            with patch.object(report, "time", return_value=1050):
                self.assertEqual(len(self.call(*args)["attention"]), 2)

    def test_anonymous_rearm_tracks_exact_decisions_and_scope(self):
        result = self.call(
            "watch", "--lane", "x y", "--timeout", "3", "--repo", "org/repo"
        )
        self.assertEqual(result["attention"], [item("old")])
        self.clock.sleep.assert_not_called()
        args = shlex.split(result["next"])[1:]
        again = self.call(*args)
        self.assertEqual(again["status"], "timeout")
        self.assertEqual(self.now, 1003)
        self.assertEqual(self.view.call_count, 3)
        self.assertEqual(again["next"], result["next"])
        self.view.return_value["attention"].append(item("urgent", 0))
        changed = self.call(*args)
        self.assertEqual(changed["attention"], [item("urgent", 0)])
        self.assertEqual(self.call(*shlex.split(changed["next"])[1:])["attention"], [])
        args[args.index("x y")] = "other"
        self.assertNotEqual(CliRunner().invoke(self.cli, args).exit_code, 0)

    def test_session_deadline_known_loss_and_preview(self):
        os.environ["AOS_SESSION_ID"] = "hidden-session"
        args = ["watch", "--pr", "2", "--timeout", "0"]
        self.call(*args, "--dry-run")
        first = self.call(*args)
        self.assertNotIn("hidden-session", str(first))
        self.assertTrue(first["attention"])
        self.assertFalse(self.call(*args)["attention"])
        self.assertEqual(self.call(*args, "--lost"), first)
        os.environ["AOS_SESSION_ID"] = "different"
        self.assertTrue(self.call(*args)["attention"])
        self.advance(watch._REMINDER - 1)
        self.assertTrue(self.call("watch", "--pr", "2", "--timeout", "5")["attention"])
        self.clock.sleep.assert_called_once_with(1)

    def test_mail_privacy_priority_paging_and_resolution(self):
        os.environ["AOS_PUBLIC_AGENT"] = "author"
        total = watch._BATCH + 1
        for n in range(total):
            priority = "urgent" if n == total - 1 else "low"
            receipt = self.call(
                "message",
                "--to",
                "reader",
                "--priority",
                priority,
                "--body",
                "private\nquestion",
                "--trace",
            )
            self.assertNotIn("question", str(receipt))
        self.assertFalse(mail.attention(self.api, "other"))
        self.assertFalse(mail.attention(self.api, None))
        self.assertNotIn("question", str(mail.attention(self.api, "author")))
        self.assertNotEqual(
            CliRunner().invoke(self.cli, ["message", "--resolve", "1"]).exit_code, 0
        )
        os.environ["AOS_PUBLIC_AGENT"] = "reader"
        self.view.side_effect = lambda api, observer, **_: {
            "attention": mail.attention(api, observer)
        }
        first = self.call("watch", "--timeout", "0")
        self.assertEqual(first["omitted"], 1)
        self.assertEqual(first["attention"][0]["sequence"], total)
        self.assertIn("private\nquestion", first["attention"][0]["summary"])
        self.assertNotIn("question", first["next"])
        rest = self.call(*shlex.split(first["next"])[1:])
        self.assertEqual([i["sequence"] for i in rest["attention"]], [total - 1])
        self.call("message", "--resolve", str(total))
        self.assertEqual(len(mail.attention(self.api, "author")), total - 1)

    def test_no_storage_continuation_and_missed_event(self):
        self.api.client.root = self.root / "missing"
        os.environ["AOS_SESSION_ID"] = "active"
        first = self.call("watch", "--timeout", "20")
        self.assertIn("warning", first)
        self.view.side_effect = [
            {"attention": [item("old")]},
            {"attention": [item("new")]},
        ]
        result = self.call(*shlex.split(first["next"])[1:])
        self.assertEqual(result["attention"], [item("new")])
        self.clock.sleep.assert_called_once_with(watch._POLL)
        self.assertEqual(
            mail.attention(self.api, "reader")[0]["id"], "mail:unavailable"
        )
        self.assertNotEqual(
            CliRunner()
            .invoke(self.cli, ["message", "--to", "author", "--body", "something"])
            .exit_code,
            0,
        )

    def test_unsaved_deferral_urgent_arrival_and_original_deadline(self):
        self.api.client.root = self.root / "missing"
        self.view.side_effect = [
            {"attention": [item("old")]},
            {"attention": [item("old"), item("urgent", 0)]},
            {"attention": [item("old"), item("urgent", 0)]},
            {"attention": [item("old"), item("urgent", 0)]},
        ]
        first = self.call(
            "watch", "--pr", "9", "--timeout", "20", "--defer-until", "1015"
        )
        self.assertEqual(first["attention"], [item("urgent", 0)])
        self.assertEqual(first["next_reminder"], 1015)
        second = self.call(*shlex.split(first["next"])[1:])
        self.assertEqual(second["attention"], [item("old")])
        self.assertEqual(self.now, 1015)

    def test_unsaved_deferral_rechecks_predecessor(self):
        self.api.pull = lambda n: SimpleNamespace(
            merged_at="done" if n == 4 and self.now > 1000 else None
        )
        result = self.call(
            "watch",
            "--pr",
            "9",
            "--timeout",
            "30",
            "--defer-until",
            "2000",
            "--depends",
            "4",
        )
        self.assertEqual(result["attention"], [item("old")])
        self.assertEqual(self.now, 1010)

    def test_board_deadline_wakes_before_poll_interval(self):
        self.view.side_effect = [
            {"attention": [{**item("hold"), "deferred_until": 1002}]},
            {"attention": [item("review")]},
        ]
        result = self.call("watch", "--fleet", "--timeout", "3")
        self.assertEqual(result["attention"], [item("review")])
        self.assertEqual(self.now, 1002)

    def test_short_deferral_takes_precedence_over_session_reminder(self):
        os.environ["AOS_SESSION_ID"] = "active"
        self.call("watch", "--pr", "5", "--timeout", "0")
        result = self.call(
            "watch", "--pr", "5", "--timeout", "20", "--defer-until", "1004"
        )
        self.assertEqual(self.now, 1004)
        self.assertEqual(result["attention"], [item("old")])

    def test_private_mail_survives_projection_eviction(self):
        path = self.root / "body"
        path.write_text("private body")
        self.call("message", "--to", "reader", "--body-file", str(path), "--dry-run")
        self.assertFalse(mail.attention(self.api, "reader"))
        self.call("message", "--to", "reader", "--body-file", str(path))
        cache = mail.cache_for(self.api)
        self.assertTrue(cache.set_timer("x", "y", 1))
        self.assertEqual(cache.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(cache.path.parent.stat().st_mode & 0o777, 0o700)
        removed = cache._run(
            lambda db: db.execute("DELETE FROM timers").rowcount, write=True
        )
        self.assertEqual(removed, 1)
        self.assertIn("private body", mail.attention(self.api, "reader")[0]["summary"])
        self.api.repository = Repository("different.org", "id", "org/repo", "main")
        self.assertFalse(mail.attention(self.api, "reader"))

    def test_ten_observers_share_predecessor_reads_even_on_failure(self):
        self.api.pull = Mock(
            side_effect=[
                ForgeError("offline"),
                SimpleNamespace(merged_at=None),
                SimpleNamespace(merged_at="done"),
            ]
        )
        for merged in (False, False, True):
            for _ in range(10):
                result = self.call(
                    "watch",
                    "--pr",
                    "9",
                    "--timeout",
                    "0",
                    "--defer-until",
                    "2000",
                    "--depends",
                    "4",
                )
                self.assertEqual(bool(result["attention"]), merged)
            self.advance(watch._POLL)
        self.assertEqual(self.api.pull.call_count, 3)

    def test_cold_refresh_preserves_unsaved_deferral(self):
        self.view.return_value = {"attention": [], "refreshing": True}
        result = self.call(
            "watch", "--pr", "9", "--timeout", "0", "--defer-until", "1015"
        )
        self.assertIn("--defer-until 1015", result["next"])
        self.view.return_value = {"attention": [item("old")]}
        self.assertEqual(self.call(*shlex.split(result["next"])[1:])["attention"], [])

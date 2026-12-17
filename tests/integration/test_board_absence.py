"""Require evidence for lost writes and keep repaired intents terminal."""

import json
import subprocess
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from click.testing import CliRunner

from aos.core.api import Caller, Refused
from aos.plugins.board.absence import abandon
from aos.plugins.board.commands import board
from aos.plugins.board.github import GitHub, publication_guard, publish
from aos.plugins.board.lifecycle import rotate
from aos.plugins.board.recovery import recover
from aos.sdk import connect
from tests.integration.test_board_lifecycle import Forge


class Absence(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.operator = self.enterContext(connect(root))
        self.operator.call(
            "seat.bind",
            {"seat": "d", "execution": "e", "identity": "id", "role": "director"},
        )
        self.director = self.enterContext(connect(root, Caller("d", "e")))
        self.forge = Forge()
        rotate(self.director, self.forge, None, "opening", "Board")
        self.issue = self.forge.issue(1)
        self.issue.update(comments=0, updated_at="2026-01-01T00:00:00Z")
        with (
            patch.object(self.forge, "post", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            self.send()
        self.entry = self.pending()[0]
        self.marker = self.entry["marker"]

    def pending(self):
        return self.operator.provider_call("board.outstanding", {}).data["entries"]

    def send(self, intent="launch"):
        return publish(self.director, self.forge, "ops", "Continue", intent)

    def abandon(self, evidence="incident-41", stopped=True, actor=None):
        return abandon(
            actor or self.operator,
            self.forge,
            self.marker,
            publisher_stopped=stopped,
            evidence=evidence,
        )

    def test_absent_fences_retries_and_late_confirmation_then_allows_rotation(self):
        with self.assertRaisesRegex(Refused, "reconcile_destination"):
            recover(self.operator, self.forge)
        with self.assertRaisesRegex(Refused, "reconcile_destination"):
            self.send()
        self.assertEqual(
            rotate(self.director, self.forge, 1, "r", "New").code,
            "board.reconcile_first",
        )
        self.assertEqual(self.abandon().code, "committed")
        self.assertEqual(self.abandon().code, "unchanged")
        self.assertEqual(self.abandon("other").code, "board.conflicting_evidence")
        self.assertFalse(self.pending())
        self.assertIsNone(self.operator.state.read("effects/seat/d")[1])
        self.assertEqual(self.send().code, "board.intent_abandoned")
        payload = {
            k: v for k, v in self.entry.items() if k not in ("sender", "execution")
        }
        late = self.director.provider_call("board.confirm", {**payload, "comment": 12})
        self.assertEqual(late.code, "board.intent_abandoned")
        self.assertFalse(self.operator.store.counts())
        self.assertEqual(rotate(self.director, self.forge, 1, "r", "New").exit_code, 0)
        self.assertEqual(self.send().code, "board.intent_abandoned")
        self.assertEqual(self.send("new-intent").outcome, "pending")
        self.assertEqual(self.forge.writes.count(("comment", 1)), 0)
        self.assertEqual(self.forge.writes.count(("comment", 2)), 1)

    def test_repair_of_lane_report_leaves_unrelated_directive_pending(self):
        self.director.call(
            "seat.bind",
            {
                "seat": "c",
                "role": "coordinator",
                "lane": "ops",
                "identity": "sam",
                "parent": "d",
                "execution": "c1",
            },
        )
        lane = self.enterContext(
            connect(self.operator.store.directory, Caller("c", "c1"))
        )
        with (
            patch.object(self.forge, "post", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            publish(lane, self.forge, "ops", "Ready", "report-1", report=True)
        self.marker = next(r["marker"] for r in self.pending() if r["sender"] == "c")
        self.assertEqual(self.abandon().code, "committed")
        self.assertEqual(self.pending(), [self.entry])
        self.assertIsNone(self.operator.state.read("effects/seat/c")[1])
        self.assertIsNotNone(self.operator.state.read("effects/seat/d")[1])
        self.assertEqual(
            publish(lane, self.forge, "ops", "Ready", "report-1", report=True).code,
            "board.intent_abandoned",
        )
        self.assertFalse(self.operator.store.counts())

    def test_orphaned_post_keeps_repair_locked_until_child_exit(self):
        # Simulate the publisher losing its descriptor while gh is still running.
        def spawn(args, **kwargs):
            self.child = self.enterContext(
                subprocess.Popen(
                    [sys.executable, "-c", "import sys; sys.stdin.read()"],
                    stdin=subprocess.PIPE,
                    pass_fds=kwargs.get("pass_fds", ()),
                )
            )
            return SimpleNamespace(stdout=b"{}")

        with publication_guard(self.director), patch("subprocess.run", spawn):
            GitHub("example/project").post(1, "order")
        with self.assertRaisesRegex(Refused, "publisher_busy"):
            self.abandon()
        self.child.communicate(timeout=5)
        with publication_guard(self.operator, repair=True):
            pass

    def test_repair_requires_exclusive_access_operator_and_proof(self):
        self.assertEqual(
            self.operator.call("board.abandon", {}).code, "provider_required"
        )
        self.assertEqual(self.abandon(actor=self.director).code, "role_denied")
        for proof, stopped in [(" ", True), ("audit", False)]:
            with self.assertRaisesRegex(Refused, "shutdown_evidence_required"):
                self.abandon(proof, stopped)

        def pause_before_post(*args):
            with self.assertRaisesRegex(Refused, "publisher_busy"):
                self.abandon()
            raise TimeoutError

        with (
            patch.object(self.forge, "post", side_effect=pause_before_post),
            self.assertRaises(TimeoutError),
        ):
            self.send("other")
        self.assertEqual(self.abandon().code, "committed")
        self.assertEqual(len(self.pending()), 1)

    def test_absence_scan_refuses_partial_changed_and_ambiguous_evidence(self):
        self.issue["comments"] = 1
        with self.assertRaisesRegex(Refused, "incomplete_comments"):
            self.abandon()
        self.forge.post(1, "An unrelated comment")
        with (
            patch.object(
                self.forge,
                "issue",
                side_effect=[self.issue, {**self.issue, "updated_at": "changed"}],
            ),
            self.assertRaisesRegex(Refused, "incomplete_comments"),
        ):
            self.abandon()
        self.issue["comments"] = 2
        self.forge.post(1, "Edited marker " + self.marker)
        with self.assertRaisesRegex(Refused, "marker_present"):
            self.abandon()
        self.assertEqual(self.pending(), [self.entry])
        self.assertFalse(self.operator.store.counts())

    def test_failed_transaction_preserves_both_sides_of_the_attempt(self):
        db = self.operator.store.db
        before = self.operator.state.scan("effect/")
        db.execute("""CREATE TEMP TRIGGER stop BEFORE UPDATE ON resource
                    WHEN NEW.key LIKE 'publication/%'
                    BEGIN SELECT RAISE(ABORT,'fault'); END""")
        self.assertEqual(self.abandon().code, "storage_error")
        self.assertEqual(self.pending(), [self.entry])
        self.assertEqual(self.operator.state.scan("effect/"), before)
        self.assertIsNotNone(self.operator.state.read("effects/seat/d")[1])
        db.execute("DROP TRIGGER stop")
        self.assertEqual(self.abandon().code, "committed")
        row = json.loads(self.operator.state.read("publication/" + self.marker)[1])
        effect = json.loads(
            self.operator.state.read("effect/" + row["effect"]["key"])[1]
        )
        self.assertEqual((row["phase"], effect["phase"]), ("absent", "absent"))
        self.assertNotIn("incident-41", str((row, effect)))

    def test_operator_cli_lists_publisher_and_requires_explicit_exit_evidence(self):
        workspace = SimpleNamespace(
            managed=True,
            receiver=None,
            repository=self.forge.repo,
            verify_repository=lambda repo: self.assertEqual(repo, self.forge.repo),
            authority=lambda **kw: nullcontext(self.operator),
        )
        run = CliRunner(env={"AOS_RAW_JSON": "1"})
        pending = run.invoke(board, ["pending"], obj=workspace)
        self.assertEqual(pending.exit_code, 0, pending.output)
        entry = json.loads(pending.output)["data"]["entries"][0]
        self.assertEqual((entry["sender"], entry["execution"]), ("d", "e"))
        args = ["abandon", entry["marker"], "--evidence", "audit"]
        self.assertEqual(run.invoke(board, args, obj=workspace).exit_code, 2)
        with patch(
            "aos.plugins.board.commands.abandon.GitHub", return_value=self.forge
        ):
            result = run.invoke(board, [*args, "--publisher-stopped"], obj=workspace)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(json.loads(result.output)["data"]["phase"], "absent")

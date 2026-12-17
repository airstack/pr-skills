"""Lose requests and replies on both sides of the board publication fence."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.core.api import Caller, Refused
from aos.plugins.board.absence import resolve_pending
from aos.plugins.board.body import version
from aos.plugins.board.lifecycle import rotate
from aos.plugins.board.maintenance import maintain
from aos.sdk import connect
from tests.integration.test_board_lifecycle import Forge


class Recovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.op = self.enterContext(connect(self.root))
        self.ok(
            self.op, "seat.bind", seat="d", execution="e", role="director", identity="a"
        )
        self.d = self.enterContext(connect(self.root, Caller("d", "e")))
        self.f = Forge()

    def ok(self, actor, op, **args):
        result = actor.call(op, args)
        self.assertEqual(result.exit_code, 0, result)
        return result.data

    def pending(self):
        return self.op.provider_call("board.outstanding", {}).data.get("transition")

    def settle(self, applied=False, evidence="proof", marker=None):
        return resolve_pending(
            self.op,
            self.f,
            marker or self.pending()["marker"],
            publisher_stopped=True,
            evidence=evidence,
            applied=applied,
        )

    def interrupt(self, method, call):
        api = self.f.api

        def stop(path, body=None, **kw):
            if body and kw.get("method", "POST") == method:
                with self.assertRaisesRegex(Refused, "publisher_busy"):
                    self.settle()
                raise TimeoutError
            return api(path, body, **kw)

        with patch.object(self.f, "api", stop), self.assertRaises(TimeoutError):
            call()

    def create(self, intent="first"):
        return rotate(self.d, self.f, None, intent, "Board")

    def test_absent_create_and_plan_retire_intents(self):
        self.interrupt("POST", self.create)
        marker = self.pending()["marker"]
        with (
            patch("aos.plugins.board.lifecycle.sleep"),
            self.assertRaisesRegex(Refused, "reconcile_creation"),
        ):
            self.create()
        self.assertEqual(self.create("second").code, "board.reconcile_first")
        self.assertEqual(self.settle().data["phase"], "absent")
        self.assertEqual(self.settle(marker=marker).code, "unchanged")
        self.assertEqual(self.create().code, "board.intent_abandoned")
        self.assertIsNone(self.op.state.read("effects/seat/d")[1])
        self.assertEqual(self.create("second").exit_code, 0)
        before = version(self.f.issue(1))

        def plan():
            return maintain(self.d, self.f, 1, "plan", "plan", before, "Deploy")

        self.interrupt("PATCH", plan)
        with self.assertRaisesRegex(Refused, "stale_board"):
            self.settle(True)
        self.assertEqual(self.settle().data["phase"], "absent")
        self.assertEqual(plan().code, "board.intent_abandoned")
        self.assertEqual(maintain(self.d, self.f, 1, "heartbeat", "next").exit_code, 0)
        self.assertIsNone(self.pending())

    def test_applied_plan_verified_during_handoff_then_successor_can_continue(self):
        self.create()
        args = (self.f, 1, "plan", "p", version(self.f.issue(1)), "Deploy")
        self.f.drop = ("PATCH", 1)
        with self.assertRaises(TimeoutError):
            maintain(self.d, *args)
        step = {"seat": "d", "transfer": "t"}
        self.ok(self.op, "handoff.begin", **step, execution="e", reason="lost")
        claim = "f" * 64
        self.ok(
            self.op,
            "handoff.disable",
            **step,
            execution="e",
            evidence="shutdown",
            receiver_disabled=True,
            successor="new",
            route="t3:new",
            routing_verified=True,
            claim_sha256=sha256(claim.encode()).hexdigest(),
        )
        successor = self.enterContext(connect(self.root, Caller("d", "new")))
        self.ok(successor, "handoff.bind", **step, claim=claim)
        self.assertTrue(self.ok(self.op, "handoff.inventory", seat="d")["blocked"])
        with self.assertRaisesRegex(Refused, "stale_board"):
            self.settle()
        self.assertEqual(self.settle(True).data["phase"], "confirmed")
        inventory = self.ok(self.op, "handoff.inventory", seat="d")
        self.assertFalse(inventory["blocked"])
        self.ok(successor, "handoff.attest", **step, snapshot=inventory["snapshot"])
        self.ok(self.op, "handoff.complete", **step, successor="new")
        self.assertEqual(maintain(successor, *args).code, "unchanged")
        self.assertEqual(self.f.writes, [("POST", 1), ("PATCH", 1)])

    def test_partial_rotation_verifies_destination_before_operator_confirmation(self):
        from contextlib import nullcontext
        from types import SimpleNamespace

        from click.testing import CliRunner

        from aos.plugins.board.commands import board

        self.create()
        args = (self.d, self.f, 1, "next", "New")
        self.f.drop = ("POST", 2)
        with self.assertRaises(TimeoutError):
            rotate(*args)
        marker = self.pending()["marker"]
        body = self.f.issue(2)["body"]
        self.f.issue(2)["body"] += "\nUnexpected"
        with self.assertRaisesRegex(Refused, "unverified_destination"):
            self.settle(True)
        self.f.issue(2)["body"] = body
        workspace = SimpleNamespace(
            managed=True,
            receiver=None,
            repository=self.f.repo,
            verify_repository=lambda repo: self.assertEqual(repo, self.f.repo),
            authority=lambda: nullcontext(self.op),
        )
        with patch("aos.plugins.board.commands.reconcile.GitHub", return_value=self.f):
            result = CliRunner().invoke(
                board,
                ["reconcile", marker, "--publisher-stopped", "--evidence", "observed"],
                obj=workspace,
            )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(self.pending()["retry_close"])
        self.assertIsNone(self.op.state.read("effects/seat/d")[1])
        ready = {"execution": "e", "report": "verified"}
        retire = {"seat": "d", "execution": "e"}
        self.assertEqual(
            self.d.provider_call("thread.ready", ready).code,
            "seat.board_transition_open",
        )
        self.assertEqual(
            self.op.call("seat.retire", retire).code, "seat.board_transition_open"
        )
        step = {"seat": "d", "transfer": "check"}
        self.ok(self.op, "handoff.begin", **step, execution="e", reason="lost")
        inventory = self.ok(self.op, "handoff.inventory", seat="d")
        self.assertIn("board-transition/" + marker, inventory["obligations"])
        self.assertFalse(inventory["blocked"])
        self.ok(self.op, "handoff.abort", **step)
        self.assertEqual(rotate(*args).exit_code, 0)
        self.assertTrue(self.d.provider_call("thread.ready", ready).data["ready"])
        self.ok(self.op, "seat.retire", **retire)
        self.assertEqual(self.f.writes, [("POST", 1), ("POST", 2), ("PATCH", 1)])

    def test_report_absence_needs_complete_stable_scan(self):
        self.create()
        issue = self.f.issue(1)
        issue.update(comments=1, updated_at="first")
        args = (self.d, self.f, 1, "close", "final", version(issue), "Done")
        with (
            patch.object(self.f, "post", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            maintain(*args)
        with self.assertRaisesRegex(Refused, "incomplete_comments"):
            self.settle()
        issue["comments"] = 0
        with (
            patch.object(
                self.f, "issue", side_effect=[issue, {**issue, "updated_at": "changed"}]
            ),
            self.assertRaisesRegex(Refused, "unstable_destination"),
        ):
            self.settle()
        self.assertEqual(self.settle().data["phase"], "absent")
        self.assertEqual(maintain(*args).code, "board.intent_abandoned")
        self.assertEqual(self.f.writes, [("POST", 1)])

    def test_rotation_close_only_rearms_once_and_never_recreates(self):
        self.create()

        def again():
            return rotate(self.d, self.f, 1, "second", "New")

        self.interrupt("PATCH", again)
        with self.assertRaisesRegex(Refused, "reconcile_closure"):
            again()
        with self.assertRaisesRegex(Refused, "stale_board"):
            self.settle(True)
        self.assertEqual(self.settle().data["phase"], "retry_close")
        self.assertIsNone(self.op.state.read("effects/seat/d")[1])
        self.interrupt("PATCH", again)
        self.assertEqual(self.settle().code, "unchanged")
        with self.assertRaisesRegex(Refused, "reconcile_closure"):
            again()
        self.assertEqual(self.settle(evidence="new-proof").code, "committed")
        self.f.drop = ("PATCH", 1)
        with self.assertRaises(TimeoutError):
            again()
        self.assertEqual(self.settle(True).data["phase"], "confirmed")
        self.assertEqual(again().code, "unchanged")
        self.assertEqual(self.f.writes, [("POST", 1), ("POST", 2), ("PATCH", 1)])

    def test_lost_creation_and_report_and_absent_close(self):
        self.f.drop = ("POST", 1)
        with self.assertRaises(TimeoutError):
            self.create()
        with self.assertRaisesRegex(Refused, "unexpected_active_issue"):
            self.settle()
        self.assertEqual(self.settle(True).data["phase"], "confirmed")
        args = (self.d, self.f, 1, "close", "final", version(self.f.issue(1)), "Done")
        self.f.drop = ("comment", 1)
        with self.assertRaises(TimeoutError):
            maintain(*args)
        self.f.issue(1).update(comments=1)
        with self.assertRaisesRegex(Refused, "marker_present"):
            self.settle()
        self.assertEqual(self.settle(True).data["phase"], "retry_close")
        self.interrupt("PATCH", lambda: maintain(*args))
        self.assertEqual(self.settle().data["phase"], "retry_close")
        self.f.drop = ("PATCH", 1)
        with self.assertRaises(TimeoutError):
            maintain(*args)
        self.assertEqual(self.settle(True, "closed").data["phase"], "confirmed")
        self.assertEqual(self.f.writes, [("POST", 1), ("comment", 1), ("PATCH", 1)])

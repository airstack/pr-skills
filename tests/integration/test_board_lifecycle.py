"""Only the director owning a verified, current board can edit or close it."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from click.testing import CliRunner

from aos.core.api import Caller, Refused
from aos.plugins.board.body import sections, version
from aos.plugins.board.commands import board
from aos.plugins.board.github import publish
from aos.plugins.board.lifecycle import rotate
from aos.plugins.board.maintenance import maintain
from aos.sdk import connect
from tests.integration.test_publication import Boards


class Forge(Boards):
    def __init__(self):
        super().__init__()
        self.comments_by_issue = {}

    def active(self):
        active = [r for r in self.rows.values() if r["state"] == "open"]
        if len(active) != 1:
            raise Refused("board.expected_one_active_issue")
        return active[0]

    def post(self, n, body):
        posts = self.comments_by_issue.setdefault(n, [])
        row = {
            "body": body,
            "user": self.api("user"),
            "issue_url": self.issue(n)["url"],
            "id": len(posts) + 1,
        }
        posts.append(row)
        self.writes.append(("comment", n))
        if self.drop == ("comment", n):
            self.drop = None
            raise TimeoutError
        return row

    def comments(self, n):
        return iter(self.comments_by_issue.get(n, []))


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch("aos.plugins.tags.signature.trusted", return_value=(".aos", {}))
        )
        root = Path(self.enterContext(TemporaryDirectory()))
        self.operator = self.enterContext(connect(root))
        self.operator.call(
            "seat.bind",
            {"seat": "d", "execution": "e", "role": "director", "identity": "lead"},
        )
        self.director = self.enterContext(connect(root, Caller("d", "e")))
        self.director.call(
            "seat.bind",
            {
                "seat": "c",
                "execution": "ce",
                "role": "coordinator",
                "parent": "d",
                "lane": "deploy",
                "identity": "co",
            },
        )
        self.lane = self.enterContext(connect(root, Caller("c", "ce")))
        self.forge = Forge()
        started = rotate(self.director, self.forge, None, "initial", "Board")
        self.assertEqual(started.exit_code, 0)
        self.expected = version(self.forge.issue(1))

    def change(self, *args):
        return maintain(self.director, self.forge, 1, *args)

    def test_signed_orders_and_close_keep_exact_destination(self):
        for sender, role, report in (
            (self.director, "pr-director", False),
            (self.lane, "pr-coordinator", True),
        ):
            args = (sender, self.forge, "deploy", "Go", role)
            self.forge.drop = ("comment", 1)
            with self.assertRaises(TimeoutError):
                publish(*args, report=report)
            row = self.forge.comments_by_issue[1][-1]
            self.assertEqual(row["body"].count("– From " + role), 1)
            original = row["body"]
            row["body"] += " changed"
            with self.assertRaisesRegex(Refused, "board.unverified_destination"):
                publish(*args, report=report)
            row["body"] = original
            self.assertEqual(publish(*args, report=report).exit_code, 0)
        self.assertEqual(
            self.change("close", "end", self.expected, "Done").exit_code, 0
        )
        posts = self.forge.comments_by_issue[1]
        self.assertEqual(len(posts), 3)
        self.assertEqual(posts[-1]["body"].count("– From pr-director"), 1)

    def test_signed_directive_retry_after_signature_change(self):
        args = (self.director, self.forge, "deploy")
        self.forge.drop = ("comment", 1)
        with self.assertRaises(TimeoutError):
            publish(*args, "Go", "order")
        row = self.forge.comments_by_issue[1][0]
        original = row["body"]
        with patch(
            "aos.plugins.tags.signature.trusted",
            return_value=(
                ".aos",
                {"signatures": {"footer": "new footer", "tagFields": []}},
            ),
        ):
            with self.assertRaisesRegex(Refused, "intent_reused"):
                publish(*args, "Stop", "order")
            row["body"] = original.rsplit("\n\n", 1)[0] + "\n\nnew footer"
            with self.assertRaisesRegex(Refused, "unverified_destination"):
                publish(*args, "Go", "order")
            row["body"] = original
            self.assertEqual(publish(*args, "Go", "order").exit_code, 0)
            self.assertEqual(publish(*args, "Go", "order").code, "unchanged")
        self.assertEqual(len(self.forge.comments_by_issue[1]), 1)

    def test_close_retry_checks_original_signature(self):
        args = ("close", "stop", self.expected, "Done")
        self.forge.drop = ("comment", 1)
        with self.assertRaises(TimeoutError):
            self.change(*args)
        row = self.forge.comments_by_issue[1][0]
        original = row["body"]
        with patch(
            "aos.plugins.tags.signature.trusted",
            return_value=(".aos", {"signatures": {"footer": ""}}),
        ):
            row["body"] = original.rsplit("\n\n", 1)[0]
            with self.assertRaisesRegex(Refused, "invalid_report"):
                self.change(*args)
            row["body"] = original
            self.assertEqual(self.change(*args).exit_code, 0)

    def test_unsigned_legacy_retries_do_not_republish(self):
        args = (self.director, self.forge, "deploy", "Go", "order")
        close = ("close", "stop", self.expected, "Done")
        for send in (lambda: publish(*args), lambda: self.change(*close)):
            self.forge.drop = ("comment", 1)
            with (
                patch(
                    "aos.plugins.tags.signature.trusted",
                    return_value=(
                        ".aos",
                        {"signatures": {"footer": "", "tagFields": []}},
                    ),
                ),
                self.assertRaises(TimeoutError),
            ):
                send()
            self.assertNotIn("– From", self.forge.comments_by_issue[1][-1]["body"])
            self.assertEqual(send().exit_code, 0)
        self.assertEqual(len(self.forge.comments_by_issue[1]), 2)

    def test_delayed_label_index_does_not_repeat_post(self):
        api = self.forge.api
        stale = [True] * 6
        closing = ["open", "closed"]

        def delayed(path, *args, **kwargs):
            rows = api(path, *args, **kwargs)
            if "?labels=" in path and len(rows) == 2 and stale:
                stale.pop()
                return rows[:1]
            if (
                "?labels=" in path
                and self.forge.rows[1]["state"] == "closed"
                and closing
            ):
                return [*rows, {**self.forge.rows[1], "state": closing.pop()}]
            return rows

        self.forge.api = delayed
        with patch("aos.plugins.board.lifecycle.sleep") as pause:
            result = rotate(self.director, self.forge, 1, "rotate", "New")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(pause.call_count, 8)
        self.assertEqual(self.forge.writes.count(("POST", 2)), 1)

    def test_missing_successor_stops_after_bounded_reads(self):
        api = self.forge.api

        def hidden(path, *args, **kwargs):
            rows = api(path, *args, **kwargs)
            return rows[:1] if "?labels=" in path else rows

        self.forge.api = hidden
        with (
            patch("aos.plugins.board.lifecycle.sleep") as pause,
            self.assertRaisesRegex(Refused, "board.reconcile_creation"),
        ):
            rotate(self.director, self.forge, 1, "rotate", "New")
        self.assertEqual(pause.call_count, 7)
        self.assertEqual(self.forge.writes.count(("POST", 2)), 1)
        self.assertEqual(self.forge.issue(1)["state"], "open")

    def test_plan_retry_heartbeat_rotation_and_old_order(self):
        self.assertEqual(
            publish(
                self.director, self.forge, "deploy", "take #12", "directive"
            ).exit_code,
            0,
        )
        plan = ("plan", "p1", self.expected, "Ship #12")
        self.forge.drop = ("PATCH", 1)
        with self.assertRaises(TimeoutError):
            self.change(*plan)
        self.assertEqual(self.change("heartbeat", "tick").code, "board.reconcile_first")
        self.assertEqual(self.change(*plan).data["phase"], "confirmed")
        self.assertEqual(self.change(*plan).code, "unchanged")
        self.assertEqual(self.change(*plan[:-1], "other").code, "board.intent_reused")
        self.assertEqual(
            self.change("plan", "p2", self.expected, "new").code, "board.stale_version"
        )
        self.assertEqual(self.change("heartbeat", "tick").exit_code, 0)
        self.assertEqual(self.change("heartbeat", "tick").code, "unchanged")
        self.assertEqual(self.forge.writes.count(("PATCH", 1)), 2)
        _, text, heartbeat = sections(self.forge.issue(1)["body"])
        self.assertEqual(text, "Ship #12")
        self.assertTrue(heartbeat.endswith("Z"))
        self.assertEqual(
            rotate(self.director, self.forge, 1, "rotate", "New").exit_code, 0
        )
        self.assertEqual(sections(self.forge.issue(2)["body"])[1], text)
        self.assertIn("Previous board: #1", self.forge.issue(2)["body"])
        self.assertEqual(self.change("heartbeat", "old").code, "board.stale_board")
        self.assertEqual(
            self.lane.call("board.inbox", {}).data["orders"][0]["board"], 1
        )

    def test_terminal_report_and_close_each_reconcile_lost_replies(self):
        args = ("close", "stop", self.expected, "Done")
        self.forge.drop = ("comment", 1)
        with self.assertRaises(TimeoutError):
            self.change(*args)
        self.assertEqual(
            publish(self.director, self.forge, "deploy", "race", "n").code,
            "board.rotation_in_progress",
        )
        self.assertEqual(
            rotate(self.director, self.forge, 1, "blocked", "New").code,
            "board.reconcile_first",
        )
        self.forge.drop = ("PATCH", 1)
        with self.assertRaises(TimeoutError):
            self.change(*args)
        self.assertEqual(self.change(*args).data["comment"], 1)
        self.assertEqual(self.change(*args).code, "unchanged")
        self.assertEqual(self.forge.writes, [("POST", 1), ("comment", 1), ("PATCH", 1)])
        self.assertEqual(self.forge.issue(1)["state_reason"], "completed")
        self.assertIsNone(self.operator.state.read("effects/seat/d")[1])
        self.assertEqual(
            rotate(self.director, self.forge, None, "new", "Tomorrow").exit_code, 0
        )
        self.assertEqual(self.change(*args).code, "unchanged")
        self.assertEqual(self.forge.active()["number"], 2)

    def test_ambiguous_report_or_wrong_author_never_closes(self):
        args = ("close", "stop", self.expected, "Done")
        self.forge.drop = ("comment", 1)
        with self.assertRaises(TimeoutError):
            self.change(*args)
        posts = self.forge.comments_by_issue[1]
        posts.append(posts[0])
        with self.assertRaisesRegex(Refused, "reconcile_report"):
            self.change(*args)
        posts.pop()
        posts.append({"id": 2, "body": "a newer comment"})
        with self.assertRaisesRegex(Refused, "reconcile_report"):
            self.change(*args)
        posts.pop()
        posts[0]["user"]["login"] = "other"
        with self.assertRaisesRegex(Refused, "invalid_report"):
            self.change(*args)
        posts.clear()
        with self.assertRaisesRegex(Refused, "reconcile_report"):
            self.change(*args)
        self.assertEqual(self.forge.writes, [("POST", 1), ("comment", 1)])

    def test_role_scope_pause_and_manual_body_edits(self):
        self.assertEqual(
            maintain(self.lane, self.forge, 1, "heartbeat", "wrong").code, "role_denied"
        )
        self.assertEqual(
            self.director.call("board.finish", {}).code, "provider_required"
        )
        self.operator.call(
            "control.hold", {"token": "stop", "issue": 1, "action": "update"}
        )
        self.assertEqual(self.change("heartbeat", "tick").code, "issue_held")
        self.operator.call(
            "control.release", {"token": "stop", "issue": 1, "action": "update"}
        )
        self.forge.issue(1)["body"] += "\nmanual"
        self.assertEqual(self.change("heartbeat", "tick").code, "board.stale_board")
        self.assertEqual(self.forge.writes, [("POST", 1)])

    def test_cli_requires_opt_in_before_any_remote_read(self):
        workspace = SimpleNamespace(managed=True, receiver=Caller("d", "e"))
        for args in (
            "plan 1 --file - --expect abc",
            "heartbeat 1",
            "close 1 --report-file - --expect abc",
        ):
            result = CliRunner().invoke(
                board, [*args.split(), "--intent", "tick"], obj=workspace, input="work"
            )
            self.assertEqual(result.exit_code, 2, result.output)
            self.assertIn("--publish", result.output)

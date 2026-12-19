"""Offline board issue, replay and outage tests."""

import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import click
from click.testing import CliRunner

from aos.forge import Client, Collection, ForgeError
from aos.forge.facts import Comment, Issue, Outcome, Repository
from aos.plugins.scoped import board, decisions

REPO = Repository("example.org", "id", "org/project", "main")
ITEM = Issue(
    REPO,
    42,
    "issues/42",
    "Planning",
    board._BOARD + "\nManual prose",
    "open",
    "name",
    "",
    (),
)


def comment(n, body):
    return Comment(n, "name", f"comment/{n}", body, None)


class Board(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        self.api = Mock(client=Client(root, REPO.host, REPO.name), repository=REPO)
        self.api.issue.return_value = ITEM
        self.api.create_issue.return_value = Outcome("observed", "inspect", ITEM.url)
        self.api.comments.return_value = Collection((), True)
        self.api.comment.return_value = Outcome("observed", "inspect", "comment/1")
        self.enterContext(patch.object(board, "forge", return_value=self.api))

    def run_command(self, cmd, *args):
        command = next(c for c in board.ACTIONS if c.name == cmd)
        return (
            CliRunner()
            .invoke(command, args, standalone_mode=False, catch_exceptions=False)
            .return_value
        )

    def test_dedicated_issue_and_config(self):
        self.assertFalse(board.snapshot(self.api)["configured"])
        self.api.issue.return_value = replace(ITEM, body="Manual issue")
        with self.assertRaises(ForgeError):
            self.run_command("setup", "42")
        self.api.issue.return_value = ITEM
        self.assertTrue(self.run_command("init")["configured"])
        self.assertEqual(self.run_command("init")["number"], 42)
        self.api.create_issue.assert_called_once()
        self.api.issue.return_value = replace(ITEM, body="Wrong board")
        self.assertFalse(self.run_command("pause", "--fleet")["recorded"])
        self.api.comment.assert_not_called()

    def test_replay(self):
        first = decisions.prepare(
            {"action": "assign", "owner": "a", "pr": 4, "until": 10}, [], 1, "x"
        )
        race = dict(first, id="other", owner="b")
        handoff = decisions.prepare(
            {"action": "handoff", "pr": 4, "owner": "c", "until": 30}, [first], 5, "x"
        )
        marker = decisions.encode(first)
        result = decisions.replay(
            [
                comment(4, decisions.encode(handoff)),
                comment(2, decisions.encode(race)),
                comment(1, marker + "\nextra"),
                comment(3, marker),
                comment(5, "quoted " + marker),
            ]
        )
        self.assertTrue(result["complete"])
        self.assertEqual(result["records"], [first, handoff])
        self.assertEqual(result["conflicts"], [{"attempt": race, "recommended": first}])
        bad = decisions.replay(
            [
                comment(6, "<!-- scoped-work:v1 abc -->"),
                comment(7, "<!-- scoped-work:v2 e30 -->"),
            ]
        )
        self.assertFalse(bad["complete"])
        self.assertEqual(len(bad["warnings"]), 2)

    def test_assignment_uses_next_hour_and_rejects_expired_deadline(self):
        self.run_command("setup", "42")
        real_datetime = board.datetime
        with patch.object(board, "datetime", wraps=real_datetime) as clock:
            clock.now.return_value = board.datetime.fromisoformat(
                "2026-12-19T23:45:00+00:00"
            )
            for action in ("assign", "handoff"):
                result = self.run_command(
                    action, "--owner", "a", "--issue", "3", "--issue", "4"
                )
                self.assertEqual(result["until_utc"], "2026-12-20T00:45:00+00:00")
            with self.assertRaises(click.BadParameter):
                self.run_command(
                    "assign",
                    "--owner",
                    "b",
                    "--issue",
                    "5",
                    "--until",
                    "2026-12-18T23:59:00Z",
                )

    def test_scopes_and_controls(self):
        self.run_command("setup", "42")
        fields = self.run_command(
            "group", "5", "3", "--lane", "x", "--depends", "6", "--priority", "0"
        )["handoff"]
        self.assertEqual(fields["issues"], [3, 5])
        self.assertEqual(fields["depends"], [6])
        self.assertEqual(fields["priority"], 0)
        self.assertEqual(
            self.run_command("assign", "--owner", "a", "--issue", "3")["handoff"][
                "scope"
            ],
            "issues",
        )
        self.assertEqual(
            self.run_command(
                "ruling", "timing", "--lane", "x", "--owner", "a", "--default", "hold"
            )["handoff"]["default"],
            "hold",
        )
        with self.assertRaises(click.UsageError):
            self.run_command("pause", "--pr", "7", "--fleet")
        with self.assertRaises(click.BadParameter):
            self.run_command("pause", "--fleet", "--until", "never")
        drain = self.run_command("drain", "--fleet", "--until", "18:00Z")["handoff"]
        self.assertGreater(drain["review_at"], drain["until"])
        self.api.comments.return_value = Collection(
            (comment(1, decisions.encode(drain)),), True
        )
        resumed = self.run_command("resume", "--fleet", "--reason", "private text")
        self.assertTrue(resumed["reason_saved_locally"])
        self.assertNotIn("private text", str(resumed))
        payload = self.api.comment.call_args.args[1]
        self.assertRegex(payload, r"^<!-- scoped-work:v1 [A-Za-z0-9_-]+ -->\n")
        self.assertEqual(
            self.api.comment.call_args.kwargs["marker"],
            decisions.encode(resumed["handoff"]),
        )
        self.assertIn("resume", payload)
        self.assertNotIn("private text", payload)
        row = decisions.replay(
            [comment(1, decisions.encode(drain)), comment(2, payload)]
        )["records"][-1]
        self.assertEqual(row["prior"], drain["id"])
        self.assertNotIn("private text", str(row))
        self.assertFalse(
            board.append(self.api, {"action": "resume", "reason": "private"})[
                "recorded"
            ]
        )

    def test_partial_and_outage(self):
        self.run_command("setup", "42")
        row = self.run_command("pause", "--fleet", "--user")["handoff"]
        self.api.comments.return_value = Collection(
            (comment(1, decisions.encode(row)),), True
        )
        self.assertTrue(board.snapshot(self.api)["complete"])
        self.api.comments.return_value = Collection((), False)
        self.assertEqual(board.snapshot(self.api)["records"], [row])
        self.api.issue.side_effect = ForgeError("offline")
        state = board.snapshot(self.api)
        self.assertTrue(state["configured"])
        self.assertFalse(state["complete"])
        self.assertEqual(state["records"], [row])
        self.assertTrue(state["last_known"])
        self.api.issue.side_effect = None
        self.api.comments.return_value = Collection((), True)
        self.assertEqual(board.snapshot(self.api)["records"], [])

    def test_unsaved(self):
        result = self.run_command("defer", "--pr", "7", "--depends", "9")
        self.assertFalse(result["recorded"])
        self.assertTrue(result["local"])
        self.assertEqual(board.snapshot(self.api)["records"], [result["handoff"]])
        self.run_command("setup", "42")
        self.api.comment.return_value = Outcome("uncertain", "inspect")
        failure = self.run_command("hold", "--lane", "x")
        self.assertFalse(failure["recorded"])
        self.assertIn("inspect", str(failure["warnings"]))
        self.assertEqual(failure["handoff"]["lane"], "x")

    def test_deferral_recovery_and_fallback(self):
        self.run_command("defer", "--pr", "5")
        self.run_command("setup", "42")
        replacement = self.run_command("defer", "--pr", "5")
        self.assertIsNone(replacement["handoff"]["prior"])
        self.assertEqual(board.snapshot(self.api)["records"], [])
        self.api.comment.return_value = Outcome("uncertain", "inspect")
        with patch.object(board.Cache, "save_routing", return_value=False):
            failed = self.run_command("defer", "--pr", "5", "--depends", "7")
        self.assertEqual(
            failed["next"],
            f"aos watch --pr 5 --defer-until {failed['handoff']['until']} --depends 7",
        )

    def test_queue_preconditions(self):
        self.run_command("setup", "42")
        queue = {
            "action": "queue",
            "pr": 7,
            "repo": REPO.name,
            "head": "a" * 40,
            "target": "main",
            "method": "squash",
            "owner": "alice",
        }
        self.assertTrue(board.append(self.api, queue)["recorded"])
        queued = comment(1, self.api.comment.call_args.args[1])
        self.api.comments.return_value = Collection((queued,), True)
        self.assertFalse(board.snapshot(self.api)["records"][0]["auto"])
        landed = board.append(self.api, {"action": "landed", "pr": 7})
        self.assertTrue(landed["handoff"]["prior"])
        self.assertFalse(board.append(self.api, dict(queue, head="wrong"))["recorded"])

    def test_clone_shared_selection_and_idempotent_handoff(self):
        root = self.api.client.root
        self.run_command("setup", "42")
        decision = self.run_command("pause", "--fleet")["handoff"]
        self.api.comments.return_value = Collection(
            (comment(1, decisions.encode(decision)),), True
        )
        subprocess.run(
            ["git", "worktree", "add", "-q", "--orphan", "linked"], cwd=root, check=True
        )
        self.api.client.root = root / "linked"
        self.assertTrue(board.append(self.api, decision)["recorded"])
        self.assertFalse(board.append(self.api, dict(decision, user=True))["recorded"])
        self.api.comment.assert_called_once()
        self.api.client.repo = "different/repo"
        self.assertFalse(board.snapshot(self.api)["configured"])

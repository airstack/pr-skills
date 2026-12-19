"""Report and watch must rediscover work even when nobody received an event."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from click.testing import CliRunner

from aos.plugins.scoped import board, commands, policy, report, watch
from tests.unit.test_monitor import BASE, HEAD, comment, conn, node, page, review
from tests.unit.test_scoped_board import REPO


class Report(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        self.api = Mock(repository=REPO, client=Mock(repo=REPO.name, root=root))
        self.api.client.request.return_value = page([node()])
        self.enterContext(patch.dict(os.environ, AOS_SESSION_ID="one"))
        for module in (report, watch):
            self.enterContext(patch.object(module, "forge", return_value=self.api))
        self.enterContext(patch.object(board, "_config", return_value=None))
        self.enterContext(patch.object(policy, "trusted", return_value={}))
        self.cmd = commands.cli(root)

    def call(self, *args):
        result = CliRunner().invoke(self.cmd, [*args, "--json"], catch_exceptions=False)
        self.assertEqual(result.exit_code, 0, result.output)
        return json.loads(result.stdout)["data"]

    def evidence(self, pull):
        self.api.client.request.return_value = page([pull])
        args = ["report", "--pr", str(pull["number"])]
        row = self.call(*args)["rows"][0]
        result = CliRunner().invoke(self.cmd, args, catch_exceptions=False)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.api.client.request.call_count, 2)
        self.api.reviews.assert_not_called()
        self.api.comments.assert_not_called()
        self.assertFalse(row["signoff"])
        self.assertEqual(row["openings"], {"regular": 1})
        self.assertIn("aos_signoff: no", result.stdout)
        self.assertIn("For AOS signoff", result.stdout)
        self.assertIn(f"aos pr review {pull['number']}", result.stdout)
        return row, result.stdout

    def test_rc25_294_native_approval_is_visible_without_aos_signoff(self):
        row, text = self.evidence(node(294, comments=conn([])))
        self.assertEqual(row["native_approvals"], ["https://h/r/2"])
        self.assertEqual(row["head_review_comments"], [])
        self.assertIn(
            "GitHub approvals recorded on head: 1 · latest https://h/r/2", text
        )

    def test_rc26_328_plain_approval_claims_are_unverified(self):
        body = f"APPROVE at {HEAD}"
        current = dict(review(), body=body, state="COMMENTED")
        stale = dict(review(3), commit={"oid": BASE})
        dismissed = dict(review(4), state="DISMISSED")
        row, text = self.evidence(
            node(
                328,
                reviews=conn([current, stale, dismissed]),
                comments=conn(
                    [
                        comment(1, body),
                        comment(5, f"<!-- aos v2 action=ready head={HEAD} -->"),
                    ]
                ),
            )
        )
        self.assertEqual(row["native_approvals"], [])
        self.assertEqual(row["head_review_comments"], ["https://h/r/2"])
        self.assertEqual(row["discussion_comments"], ["https://h/c/1"])
        self.assertIn("GitHub COMMENTED on head (unverified)", text)
        self.assertIn("PR comments (head and verdict unverified)", text)
        self.assertNotIn("GitHub approvals recorded on head", text)
        self.assertNotIn(body, text)

    def test_replay_ignores_wait_receipts(self):
        wait = ["watch", "--fleet", "--timeout", "0"]
        first = self.call(*wait)["attention"]
        self.assertTrue(first)
        self.assertEqual(self.call(*wait)["attention"], [])
        self.assertEqual(self.call("report", "--fleet")["attention"], first)
        self.assertEqual(self.call(*wait, "--lost")["attention"], first)
        self.assertEqual(self.call("board", "reviews")["rows"][0]["pr"], 1)
        self.assertFalse(self.call("report", "--lane", "other")["rows"])

    def test_closed_pr_is_not_a_lost_wake(self):
        self.api.client.request.return_value = page([])
        self.api.pull.return_value.merged_at = "now"
        result = self.call("watch", "--pr", "1", "--timeout", "0")
        self.assertEqual(result["attention"][0]["summary"], "#1 merged")

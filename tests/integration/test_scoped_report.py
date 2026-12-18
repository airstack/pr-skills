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
from tests.unit.test_monitor import node, page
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

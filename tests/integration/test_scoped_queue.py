"""Replay shared decisions with an offline forge and a scheduled row."""

import os
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import click

from aos.forge.facts import Outcome
from aos.plugins.scoped import board, decisions, landing, workflow
from tests.integration.test_scoped_workflow import Destination
from tests.unit.test_scoped_issues import PR


class Landing(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        self.api = Destination(root)
        self.api.pr = replace(PR, draft=False)
        self.row = {"pr": 203, "position": 1, "assignments": {"landing": "lander"}}
        self.records = []
        self.enterContext(patch.dict(os.environ, AOS_PUBLIC_AGENT="lander"))
        self.enterContext(patch.object(workflow, "checkout", return_value=root))
        self.enterContext(patch.object(workflow, "forge", return_value=self.api))
        self.enterContext(
            patch.object(
                workflow,
                "brief",
                side_effect=lambda *_: {
                    "warnings": [],
                    "state": "open",
                    "review_coverage": "complete",
                    "signoff": True,
                    "test_state": "passed",
                },
            )
        )
        self.enterContext(patch.object(board, "snapshot", side_effect=self.snapshot))
        self.enterContext(patch.object(landing, "plan", side_effect=self.snapshot))
        self.enterContext(patch.object(board, "append", side_effect=self.append))

    def snapshot(self, api, **kw):
        if self.records:
            last = self.records[-1]
            self.row["queue"] = last if last["action"] == "queue" else None
        return {
            "complete": True,
            "warnings": [],
            "records": self.records,
            "rows": [self.row],
        }

    def append(self, api, fields):
        row = decisions.prepare(fields, self.records, 100, "lander")
        self.records.append(row)
        return {"recorded": True, "warnings": [], "handoff": row}

    def call(self, *args):
        return workflow.merge.main(list(args), standalone_mode=False)

    def test_manual_and_missing_executor_never_automate(self):
        for args in ([], ["--auto"]):
            if args:
                self.row["assignments"].clear()
            result = self.call("203", "--queue", *args)
            self.assertTrue(result["queued"])
            self.assertIn(PR.head, result["retry"])
            self.assertFalse(self.call("--next")["submitted"])
        self.assertFalse(self.api.merges)

    def test_only_named_lander_can_take_first(self):
        self.row["position"] = 2
        result = self.call("203", "--auto", "--method", "rebase")
        self.assertTrue(result["automatic"])
        self.assertFalse(self.call("--next")["submitted"])
        self.row["position"] = 1
        with patch.dict(os.environ, AOS_PUBLIC_AGENT="other"):
            self.assertFalse(self.call("--next")["submitted"])
        with patch.object(self.api, "merge", wraps=self.api.merge) as merge:
            self.assertEqual(self.call("--next")["merged"], "merged")
            self.assertEqual(merge.call_args.kwargs["method"], "rebase")
        self.assertFalse(self.call("--next")["submitted"])

    def test_request_cannot_follow_retarget_or_push(self):
        self.call("203", "--queue", "--auto")
        for changed in (replace(PR, target="release"), replace(PR, head="c" * 40)):
            self.api.pr = changed
            with self.assertRaisesRegex(click.ClickException, changed.head):
                self.call("--next")
        self.assertFalse(self.api.merges)

    def test_queue_storage_lost_and_override(self):
        self.row["position"] = 2
        with patch.object(
            board, "append", return_value={"recorded": False, "warnings": []}
        ):
            result = self.call("203")
        self.assertFalse(result["queued"])
        self.assertIn("watch", result["next"])
        self.assertIn(PR.head, result["proceed"])
        self.assertEqual(self.call("203", "--override", "private")["merged"], "merged")
        self.assertNotIn("private", str(self.api.posts))

    def test_lost_reply_never_repeats(self):
        self.call("203", "--queue", "--auto")
        with patch.object(
            self.api, "merge", return_value=Outcome("uncertain", "inspect")
        ) as merge:
            self.assertEqual(self.call("--next")["submitted"], "uncertain")
            self.assertFalse(self.call("--next")["submitted"])
            self.assertFalse(self.call("203")["submitted"])
            merge.assert_called_once()

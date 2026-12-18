"""Replay shared decisions with an offline forge and a scheduled row."""

import os
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, current_thread
from unittest.mock import patch

import click

from aos.forge.facts import Outcome
from aos.plugins.scoped import board, decisions, landing, scheduler, workflow
from tests.integration.test_scoped_workflow import Destination
from tests.unit.test_scoped_issues import PR
from tests.unit.test_scoped_scheduler import decision, pull


class Landing(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        self.api = Destination(root)
        self.api.pr = replace(PR, draft=False)
        self.row = {
            **landing.intent(self.api.pr, "squash"),
            "position": 1,
            "assignments": {"landing": "lander"},
        }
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

    def test_direct_read_overlaps_plan_and_postmerge_reads_overlap(self):
        before = Barrier(2, timeout=5)
        after = Barrier(2, timeout=5)
        calls = []

        def pull(number):
            if not calls:
                before.wait()
            elif self.api.pr.merged_at:
                after.wait()
            calls.append(number)
            return self.api.pr

        def plan(api):
            before.wait()
            return self.snapshot(api)

        def links(pr):
            self.assertEqual(self.api.merges, [PR.head])
            after.wait()
            return original(pr)

        original = self.api.closing_links
        with (
            patch.object(landing, "plan", side_effect=plan),
            patch.object(self.api, "pull", side_effect=pull),
            patch.object(self.api, "closing_links", side_effect=links),
        ):
            self.assertEqual(self.call("203")["merged"], "merged")
        self.assertEqual(calls, [203, 203, 203])

    def test_policy_planning_precedes_pull_and_final_read_checks_inputs(self):
        for route in ("policy.requirements", "policy.carry"):
            with self.subTest(route=route):
                self.check_policy_plan(route)

    def check_policy_plan(self, route):
        changes = [self.api.pr, replace(self.api.pr, labels=("security",))]
        calls = []

        def hooks(name):
            return (object(),) if name == route else ()

        def pull(number):
            self.assertIs(current_thread(), caller)
            calls.append(number)
            return changes.pop(0)

        def plan(api):
            self.assertEqual(calls, [])
            return self.snapshot(api)

        caller = current_thread()
        with (
            patch.object(workflow.policy_hooks, "hooks", side_effect=hooks),
            patch.object(landing, "plan", side_effect=plan),
            patch.object(self.api, "pull", side_effect=pull),
        ):
            self.assertFalse(self.call("203")["submitted"])
        self.assertFalse(self.api.merges)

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

    def test_no_unrequested_queue_write_or_duplicate(self):
        self.row["position"] = 2
        self.assertFalse(self.call("203")["submitted"])
        self.assertFalse(self.records)
        for _ in range(2):
            self.assertTrue(self.call("203", "--auto")["automatic"])
        self.assertEqual(len(self.records), 1)
        self.assertTrue(self.call("203", "--queue")["queued"])
        self.assertEqual(len(self.records), 2)

    def test_stale_request_skipped_and_successor_can_land(self):
        self.call("203", "--queue", "--auto")
        stale = dict(self.row, queue=self.records[0], queue_position=1)
        self.api.pr = replace(self.api.pr, number=204)
        self.row.update(pr=204, position=2, queue_position=1)
        self.call("204", "--queue", "--auto")
        for change in ({"head": "c" * 40}, {"target": "other"}):
            plan = self.snapshot(self.api)
            plan["rows"].insert(0, dict(stale, **change))
            self.assertEqual(landing.select(plan)["pr"], 204)
        self.assertEqual(self.call("--next")["merged"], "merged")

    def test_recheck_under_reservation_before_dequeue(self):
        self.call("203", "--queue", "--auto")
        plan = self.snapshot(self.api)
        moved = dict(plan, rows=[dict(self.row, queue_position=2)])
        with patch.object(landing, "plan", side_effect=[plan, moved]):
            self.assertFalse(self.call("--next")["submitted"])
        self.assertEqual(len(self.records), 1)
        self.assertFalse(self.api.merges)

    def test_rejected_front_releases_second_ready_request(self):
        self.records.append(
            decision("assign", role="landing", owner="lander", until=300)
        )
        pulls = [pull(n, repo=PR.repository.name, head=PR.head) for n in (203, 204)]

        def scheduled(api):
            rows = scheduler.schedule(pulls, self.records, now=100)
            return {"complete": True, "warnings": [], "rows": rows}

        with patch.object(landing, "plan", side_effect=scheduled):
            for number in (204, 203):
                self.api.pr = replace(self.api.pr, number=number)
                self.call(str(number), "--queue", "--auto")
            with (
                patch.object(
                    self.api, "merge", return_value=Outcome("rejected", "inspect")
                ),
                self.assertRaisesRegex(click.ClickException, "rejected"),
            ):
                self.call("--next")
            self.assertEqual(self.records[-1]["action"], "dequeue")
            self.assertEqual(self.records[-1]["pr"], 203)
            self.api.pr = replace(self.api.pr, number=204)
            self.assertEqual(self.call("--next")["merged"], "merged")

    def test_closed_unmerged_releases_uncertain_target(self):
        with patch.object(
            self.api, "merge", return_value=Outcome("uncertain", "inspect")
        ):
            self.assertEqual(self.call("203")["submitted"], "uncertain")
        closed = replace(self.api.pr, state="closed")
        self.api.pr = replace(self.api.pr, number=204)
        self.row.update(pr=204)
        with patch.object(
            self.api, "pull", side_effect=lambda n: closed if n == 203 else self.api.pr
        ):
            self.assertEqual(self.call("204")["merged"], "merged")

    def test_queue_storage_lost_and_override(self):
        self.row["position"] = 2
        with patch.object(
            board, "append", return_value={"recorded": False, "warnings": []}
        ):
            result = self.call("203", "--queue")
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

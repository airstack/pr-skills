"""Offline report coverage and monitoring costs over a simulated hour."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aos.forge import Collection, ForgeError
from aos.plugins.scoped import board, mail, policy, report, report_cache, review_history
from aos.plugins.scoped.cache import Cache, Observation
from aos.plugins.scoped.decisions import encode, prepare
from tests.unit.test_monitor import node, page
from tests.unit.test_scoped_board import ITEM, REPO, comment


class ReportCache(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.cache = Cache(root / "private/cache.sqlite3", REPO.id)
        self.clock = self.enterContext(
            patch.object(report_cache, "time", return_value=0)
        )
        self.api = Mock(repository=REPO, client=Mock(repo=REPO.name, root=root))
        self.api.issue.return_value = ITEM
        self.api.comments.return_value = Collection((), True)
        self.api.client.request.return_value = page([node()])
        for module, name, value in (
            (board, "_config", (REPO.id, ITEM.number)),
            (board, "_cache", self.cache),
            (mail, "cache_for", self.cache),
            (review_history, "commits", None),
            (policy, "_have", False),
            (policy, "trusted", {}),
        ):
            self.enterContext(patch.object(module, name, return_value=value))

    def hour(self, observers, moving):
        self.api.reset_mock()
        for minute in range(60):
            self.clock.return_value = minute * 60
            title = str(minute // 5 if moving else 0)
            self.api.client.request.return_value = page(
                [
                    node(
                        n,
                        title=title,
                        baseRefName=f"lane-{n % 3}",
                        body=f"<!-- scoped-issues:v1 -->\nRefs #{n + 100}\n<!-- /scoped-issues -->",
                    )
                    for n in range(1, 11)
                ]
            )
            for _ in range(observers):
                view = report_cache.collect(self.api)
                self.assertTrue(view["complete"])
                self.assertEqual([r["title"] for r in view["rows"]], [title] * 10)
        self.assertEqual(self.api.client.request.call_count, 60)
        self.assertEqual(self.api.comments.call_count, 60)
        self.assertEqual(self.api.issue.call_count, 260)
        return (
            self.api.comments.call_count
            + self.api.issue.call_count
            + self.api.client.request.call_count
        )

    def test_ten_observers_share_idle_and_active_requests(self):
        for moving, limit in ((False, 500), (True, 1000)):
            single = self.hour(1, moving)
            self.assertLessEqual(single, limit)
            self.assertEqual(single, self.hour(10, moving))

    def test_unlinked_assignments_are_scoped_and_closed_issues_drop_out(self):
        self.api.client.request.return_value = page([])
        records = [
            prepare(r, [], 0, "lead")
            for r in (
                {"action": "plan", "issues": [5, 6], "lane": "app"},
                {"action": "assign", "issues": [5, 6], "owner": "builder", "until": 10},
                {"action": "assign", "pr": 9, "owner": "closed-pr", "until": 10},
            )
        ]
        self.api.comments.return_value = Collection(
            tuple(comment(i, encode(r)) for i, r in enumerate(records)), True
        )
        self.api.issue.side_effect = lambda n: replace(
            ITEM, number=n, state="closed" if n == 6 else "open"
        )
        with patch.object(report, "time", return_value=1):
            view = report.snapshot(self.api, lane="app")
            self.assertEqual(view["next_at"], 10)
            self.assertEqual(len(view["attention"]), 1)
            self.assertIn("#5", view["attention"][0]["summary"])
            self.assertNotIn("#6", view["attention"][0]["summary"])
            self.assertFalse(report.snapshot(self.api, lane="other")["attention"])
            self.assertFalse(report.snapshot(self.api, observer="other")["attention"])
        with patch.object(report, "time", return_value=10):
            overdue = report.snapshot(self.api, observer="lead")["attention"]
            self.assertEqual(overdue[0]["priority"], 0)
            self.assertNotEqual(view["attention"][0]["id"], overdue[0]["id"])
        self.api.issues.assert_not_called()
        self.api.issue.side_effect = lambda n: ITEM if n != 6 else self._missing_issue()
        view = report.snapshot(self.api, lane="app", refresh=True)
        self.assertFalse(view["complete"])
        self.assertTrue(any("#6" in i["summary"] for i in view["attention"]))

    def _missing_issue(self):
        raise ForgeError("expected issue")

    def test_outage_retains_missing_pr_and_recovery_removes_it(self):
        report_cache.collect(self.api)
        self.api.client.request.side_effect = ForgeError("offline")
        self.clock.return_value = 60
        partial = report_cache.collect(self.api)
        self.assertFalse(partial["complete"])
        self.assertTrue(partial["warnings"])
        self.assertEqual(partial["rows"][0]["last_known"], 0)
        self.assertFalse(partial["rows"][0]["signoff"])
        self.api.client.request.side_effect = None
        self.api.client.request.return_value = page([])
        self.assertEqual(report_cache.collect(self.api, refresh=True)["rows"], [])

    def test_partial_pr_and_dependency_confirmation(self):
        self.api.client.request.return_value = page([node(mergeable="UNKNOWN")])
        self.api.pull.side_effect = [
            SimpleNamespace(merged_at="today"),
            SimpleNamespace(merged_at=None),
            ForgeError("offline"),
        ]
        with patch.object(
            board,
            "snapshot",
            return_value={
                "complete": True,
                "warnings": [],
                "records": [{"subject": "plan", "depends": [1, 2, 3, 4]}],
            },
        ):
            view = report_cache.collect(self.api)
        self.assertEqual(view["merged"], [2])
        self.assertFalse(view["complete"])
        self.assertIn("#4", " ".join(view["warnings"]))
        self.assertIn("#1", " ".join(view["warnings"]))

    def test_busy_reader_and_dead_owner(self):
        self.cache.begin_refresh(report_cache._SUBJECT, now=0, max_age=0)
        self.assertFalse(report_cache.collect(self.api)["complete"])
        self.api.client.request.assert_not_called()
        self.clock.return_value = 31
        self.assertTrue(report_cache.collect(self.api)["complete"])

    def test_corrupt_payload_rebuilt(self):
        lease = self.cache.begin_refresh(report_cache._SUBJECT, now=0, max_age=0)
        self.cache.finish_refresh(lease, Observation({"rows": None}, 0))
        self.assertTrue(report_cache.collect(self.api)["complete"])
        self.api.client.request.assert_called_once()

    def test_refresh_bypasses_linked_labels_and_exposes_gap(self):
        self.api.client.request.return_value = page(
            [node(body="<!-- scoped-issues:v1 -->\nRefs #100\n<!-- /scoped-issues -->")]
        )
        self.assertTrue(report_cache.collect(self.api)["complete"])
        self.api.issue.side_effect = [ITEM, ForgeError("offline")]
        view = report_cache.collect(self.api, refresh=True)
        self.assertFalse(view["complete"])
        self.assertFalse(view["rows"][0]["complete"])
        self.assertFalse(view["rows"][0]["signoff"])

    def test_recent_busy_snapshot_is_advisory_without_a_coverage_alarm(self):
        first = report_cache.collect(self.api)
        self.clock.return_value = 60
        self.cache.begin_refresh(report_cache._SUBJECT, now=60, max_age=0)
        with patch.object(report_cache, "sleep") as sleep:
            busy = report.snapshot(self.api, fleet=True)
        sleep.assert_not_called()
        self.assertTrue(busy["refreshing"])
        self.assertFalse(busy["complete"])
        self.assertEqual(first["rows"][0]["pr"], busy["rows"][0]["pr"])
        self.assertNotIn("coverage", [a["id"] for a in busy["attention"]])
        self.api.client.request.assert_called_once()

    def test_cold_and_forced_reads_join_a_concurrent_refresh(self):
        for stamp in (0, 1):
            self.clock.return_value = stamp
            owner = self.cache.begin_refresh(
                report_cache._SUBJECT, now=stamp, max_age=0
            )

            def publish(_delay, owner=owner, stamp=stamp):
                facts = report_cache._read(self.api, {}, stamp, True)
                self.assertTrue(
                    self.cache.finish_refresh(owner, Observation(facts, stamp))
                )

            with patch.object(report_cache, "sleep", side_effect=publish) as sleep:
                view = report_cache.collect(self.api, refresh=bool(stamp))
            sleep.assert_called_once()
            self.assertTrue(view["complete"])
            self.assertEqual(view["observed"], stamp)
            self.assertNotIn("labels", view)
        self.assertEqual(self.api.client.request.call_count, 2)

    def test_busy_does_not_hide_existing_coverage_gap(self):
        self.api.client.request.side_effect = ForgeError("offline")
        report_cache.collect(self.api)
        self.clock.return_value = 60
        self.cache.begin_refresh(report_cache._SUBJECT, now=60, max_age=0)
        view = report.snapshot(self.api, fleet=True)
        self.assertIn("coverage", [a["id"] for a in view["attention"]])

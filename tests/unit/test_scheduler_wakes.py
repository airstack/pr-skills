"""Only suppress owner work that has a later, durable enqueue signal."""

import unittest
from types import SimpleNamespace

from aos.plugins.scheduler.signals import notify, wake


class Routing(unittest.TestCase):
    def setUp(self):
        self.assignment = {
            "phase": "dispatched",
            "terminal": "land",
            "owner": "o",
            "supervisor": "d",
            "root": "d",
        }
        self.rows = {
            "reservation/pr/7": {"owner": "o"},
            "assignment/o": self.assignment,
            "seat/o": {"active": True},
        }
        self.receivers = set()
        self.ctx = SimpleNamespace(
            get=self.rows.get, notify=lambda scope, *_: self.receivers.add(scope)
        )

    def test_routine_changes_follow_queue_and_authority(self):
        for reason in ("pr.review", "pr.ci", "pr.mergeability", "pr.signoff"):
            for terminal, queued in (
                ("land", False),
                ("land", True),
                ("build", False),
                ("review", False),
            ):
                with self.subTest(reason=reason, terminal=terminal, queued=queued):
                    self.receivers.clear()
                    self.assignment["terminal"] = terminal
                    self.rows["landing/pr/7"] = {"phase": "queued"} if queued else None
                    notify(self.ctx, 7, reason)
                    expected = {"seat/o"}
                    if queued or terminal != "land":
                        expected.add("seat/d")
                    self.assertEqual(self.receivers, expected)

    def test_progress_cannot_replace_an_unread_head_change(self):
        subjects = {}
        self.ctx.notify = lambda scope, reason, subject: subjects.setdefault(
            reason, subject
        )
        notify(self.ctx, 7, "pr.head")
        notify(self.ctx, 7, "pr.ci")
        self.assertNotEqual(subjects["pr.head"], subjects["pr.ci"])

    def test_lost_owner_still_alerts_supervisor(self):
        self.rows["seat/o"] = {"active": False, "lost": True}
        notify(self.ctx, 7, "pr.ci")
        self.assertEqual(self.receivers, {"seat/d", "seat/o"})

    def test_scope_change_wins_over_simultaneous_review(self):
        row = {
            "head": "a",
            "state": "open",
            "issues": [1],
            "signals": {"discussion": "old"},
        }
        wake(self.ctx, 7, row, dict(row, issues=[2], signals={"discussion": "new"}))
        self.assertEqual(self.receivers, {"seat/d", "seat/o"})

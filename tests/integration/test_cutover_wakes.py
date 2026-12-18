"""Airship 0.8 wake regressions on enrolled state and a fake forge."""

import json
import os
from concurrent.futures import Future
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.core.api import Caller
from aos.core.engine import Authority
from aos.core.watcher.server import Watcher
from aos.plugins.board.github import publish as directive
from aos.plugins.tags.publication import publish
from tests.integration import test_publication as board
from tests.integration import test_review_landing as review
from tests.integration.test_tags import Comments


class WakeFixture(review.PublicationFixture):
    def arm(self, sid):
        watcher = Watcher(self.operator.store)
        pending = Future()
        watcher.waits[pending] = ("@self", self.actor(sid).caller)
        watcher.refresh()
        self.assertFalse(pending.done())
        return watcher, pending

    def actor(self, sid):
        return Authority(self.root.store, self.root.registry, Caller(sid, "e-" + sid))

    def drain(self, sid):
        actor = self.actor(sid)
        reasons = []
        for _ in range(20):
            result = actor.call("watch.wait", {})
            self.assertEqual(result.exit_code, 0, result)
            row = result.data["delivery"]
            if not row:
                return reasons
            reasons.append(row["signal"]["reason"])
            ack = actor.call("watch.ack", {"delivery": row["id"]})
            self.assertEqual(ack.data, {"result": "acked"})
        self.fail("delivery queue did not drain")


class DirectLanding(WakeFixture):
    def test_queued_wake_survives_a_merge_hold(self):
        hold = {"token": "pause", "pr": 7, "action": "merge"}
        self.ok(self.operator, "control.hold", **hold)
        self.assertNotIn("landing.queued", self.drain("d"))
        self.ok(self.operator, "control.release", **hold)
        self.assertEqual(self.drain("d").count("landing.queued"), 1)

    def test_enqueue_replaces_early_director_signoff_wake(self):
        director = self.drain("d")
        self.assertNotIn("pr.signoff", director)
        self.assertEqual(director.count("landing.queued"), 1)
        self.assertIn("pr.signoff", self.drain("o"))


class CutoverWakes(WakeFixture):
    lane = "deploy"

    def test_confirmation_wakes_once_without_a_forge_sweep(self):
        # The production signoff and enqueue ran during fixture setup.
        for sid in ("o", "c"):
            self.assertEqual(self.drain(sid).count("pr.signoff"), 1)
        forge = Comments()
        args = (self.actor("o"), forge, "review-release", 7, review.HEAD, "r1", "Ready")
        forge.lose_reply = True
        with self.assertRaises(TimeoutError):
            publish(*args)
        for sid in ("o", "c"):
            self.assertEqual(self.drain(sid), [])
        watcher, pending = self.arm("c")
        result = publish(*args)
        watcher.refresh()
        self.assertEqual(
            pending.result(timeout=0)["delivery"].signal.reason, "pr.review-release"
        )
        self.assertEqual(result.outcome, "pending", result)
        for sid in ("o", "c"):
            self.assertEqual(self.drain(sid), ["pr.review-release"])
        self.assertEqual(publish(*args).data, result.data)
        for sid in ("o", "c"):
            self.assertEqual(self.drain(sid), [])
        self.assertEqual(len(forge.posts), 1)

    def test_coordinator_gets_directive_without_pr_change_or_mail(self):
        self.drain("c")
        watcher, pending = self.arm("c")
        forge = board.FakeForge(self.root.state)
        forge.lose_reply = False
        post = (self.root, forge, "deploy", "Check the queue", "n1")
        self.assertEqual(directive(*post).outcome, "pending")
        watcher.refresh()
        self.assertEqual(
            pending.result(timeout=0)["delivery"].signal.reason, "board.directive"
        )
        self.assertEqual(self.drain("c"), ["board.directive"])
        self.assertEqual(len(self.actor("c").call("board.inbox", {}).data["orders"]), 1)
        self.assertEqual(directive(*post).code, "unchanged")
        self.assertEqual(self.drain("c"), [])
        self.assertEqual(len(forge.posts), 1)

    def test_independent_switch_needs_no_seat_or_running_service(self):
        directory = self.operator.store.directory
        (directory / "watch.env").write_text("AOS_UNIFIED_WATCH=yes\n")
        before = self.operator.state.describe()
        with patch.dict(
            os.environ, AOS_EXECUTION="", AOS_SEAT="", AOS_AGENT="", AOS_SKILL=""
        ):
            result = CliRunner().invoke(
                cli,
                [
                    "--repo-root",
                    str(directory.parent),
                    "--operator",
                    "--raw-json",
                    "watch",
                    "overdue",
                ],
            )
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("watcher-unavailable", json.loads(result.stdout)["alerts"])
        self.assertEqual(before, self.operator.state.describe())
        self.assertFalse((directory / "events.sqlite").exists())

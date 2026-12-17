"""Drive real notification acknowledgments on an authority clock, without sleeps."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.core.api import Caller
from aos.core.context import Workspace
from aos.plugins import decode
from aos.plugins.supervision.commands.switch import report, switch
from aos.sdk import connect


class Supervision(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.op = self.enterContext(connect(self.root))
        self.d = self.bind(self.op, "d", "director")
        self.c = self.bind(self.d, "c", "coordinator", lane="ops")
        self.o = self.bind(self.c, "o", "owner")
        self.r = self.bind(self.o, "r", "reviewer")
        self.time = self.enterContext(patch("aos.core.engine.time_ns"))
        self.enterContext(patch("aos.core.state.time_ns", self.time))
        self.at(0)

    def at(self, s):
        self.time.return_value = (1_800_000_000 + s) * 10**9

    def bind(self, parent, sid, role, **kwargs):
        execution = sid + "-exec"
        self.ok(
            parent,
            "seat.bind",
            seat=sid,
            execution=execution,
            role=role,
            identity=sid,
            parent=parent.caller.seat if parent != self.op else None,
            **kwargs,
        )
        return self.enterContext(connect(self.root, Caller(sid, execution)))

    def ok(self, a, op, **p):
        result = a.call(op, p)
        self.assertEqual(result.exit_code, 0, result)
        return result.data

    def tick(self, seconds):
        self.at(seconds)
        result = self.op.provider_call("supervision.tick", {})
        self.assertEqual(result.exit_code, 0, result)
        return result.data

    def send(self, target):
        self.ok(
            self.d,
            "inbox.send",
            target=target,
            message="job",
            subject="work",
            body="secret",
        )

    def pending(self, a):
        return a.store.wait("@self", a.caller)

    def ack(self, a):
        delivery = self.pending(a)
        self.assertEqual(a.store.ack(None, delivery.id, a.caller), "acked")

    def test_levels_backoff_no_cascade_and_cleanup(self):
        self.send("r")
        original = self.pending(self.r)
        self.assertEqual(self.tick(119)["overdue"], 0)
        self.assertIsNone(self.pending(self.o))
        self.assertEqual(self.tick(120)["overdue"], 1)
        self.assertEqual(self.pending(self.o).signal.reason, "supervision.overdue")
        self.assertEqual(self.pending(self.r), original)
        self.assertIsNone(self.pending(self.c))
        self.ack(self.o)
        self.tick(240)
        self.assertIsNone(self.pending(self.o))
        first = self.pending(self.c)
        self.assertIsNotNone(first)
        self.assertIsNone(self.pending(self.d))
        self.assertEqual(self.tick(360)["operator_due"], 0)
        self.assertIsNotNone(self.pending(self.d))
        self.assertIsNotNone(self.pending(self.o))
        health = self.tick(480)
        self.assertEqual((health["pending"], health["operator_due"]), (1, 1))
        self.assertEqual(self.pending(self.c), first)
        before = self.op.state.describe()
        self.tick(481)
        self.assertEqual(self.op.state.describe(), before)
        self.ack(self.r)
        self.assertEqual(self.tick(482)["pending"], 0)
        for receiver in (self.o, self.c, self.d):
            self.assertIsNone(self.pending(receiver))
        self.assertFalse(any(raw for _, _, raw in self.op.state.scan("supervision/")))

    def test_handoff_hold_and_resume_restart_grace(self):
        self.send("r")
        self.tick(120)
        self.assertIsNotNone(self.pending(self.o))
        target = {"seat": "o", "transfer": "move"}
        self.ok(self.c, "handoff.begin", **target, execution="o-exec", reason="test")
        self.assertEqual(self.tick(121)["held"], 1)
        self.assertIsNone(self.pending(self.d))
        self.ok(self.c, "handoff.abort", **target)
        self.assertEqual(self.tick(1000)["overdue"], 0)
        self.assertIsNone(self.pending(self.o))
        self.tick(1120)
        self.assertIsNotNone(self.pending(self.o))
        self.ok(self.op, "control.hold", token="pause", lane="ops")
        self.assertEqual(self.tick(1130)["held"], 1)
        self.assertIsNone(self.pending(self.o))
        self.ok(self.op, "control.release", token="pause", lane="ops")
        self.assertEqual(self.tick(2000)["overdue"], 0)
        self.assertEqual(self.tick(2120)["overdue"], 1)

    def test_lane_uses_the_coordinator_chain(self):
        order = self.ok(self.d, "board.accept", board=2, comment=4, lane="ops")
        self.assertEqual(self.pending(self.c).scope, "lane/ops")
        health = self.tick(120)
        self.assertEqual(health["oldest"][0]["scope"], "lane/ops")
        self.assertIsNotNone(self.pending(self.d))
        self.assertEqual(self.tick(240)["operator_due"], 1)
        self.ok(self.c, "board.read", order=order["order"])
        self.assertEqual(self.tick(241)["pending"], 0)
        self.assertIsNone(self.pending(self.d))

    def test_operator_switch_without_worker_or_director_context(self):
        self.send("d")
        self.at(120)
        self.assertEqual(self.r.call("supervision.health", {}).code, "role_denied")
        self.assertEqual(self.op.call("supervision.tick", {}).code, "provider_required")
        before = self.op.state.describe()
        workspace = Workspace(self.root, decode, True, registry)
        with patch("aos.core.watcher.client.ensure", side_effect=AssertionError):
            reply = CliRunner().invoke(switch, [], obj=workspace)
        self.assertEqual(reply.exit_code, 1, (reply.output, reply.exception))
        self.assertNotIn("secret", reply.output)
        data = json.loads(reply.output)
        self.assertEqual(data["alerts"], ["overdue-root", "watcher-unavailable"])
        self.assertEqual(self.op.state.describe(), before)
        self.assertFalse((self.root / "events.sqlite").exists())
        self.assertIsNotNone(self.pending(self.d))
        self.assertEqual(self.ok(self.d, "supervision.health")["operator_due"], 1)

    def test_switch_checks_managed_generation_and_sources(self):
        self.send("d")
        self.at(120)
        health = self.ok(self.d, "supervision.health") | {"generation": "a"}
        status = {
            "state": "running",
            "generation": "b",
            "sources": {
                k: {"state": "ok"}
                for k in (
                    "board",
                    "pulls",
                    "decisions",
                    "supervision",
                    "landing",
                    "retention",
                )
            },
        }

        def alerts():
            return report(health, status, managed=True, enabled=True)["alerts"]

        self.assertIn("generation-mismatch", alerts())
        status["generation"] = "a"
        self.assertEqual(alerts(), ["overdue-root"])
        status["sources"]["decisions"]["state"] = "stalled"
        self.assertIn("source-decisions", alerts())
        health["manual"] = True
        self.assertEqual(alerts(), [])

    def test_ack_between_plan_and_commit_prevents_a_stale_parent_wake(self):
        self.send("r")
        before = self.op.state.describe()
        self.tick(5)
        self.assertEqual(self.op.state.describe(), before)
        self.at(120)
        commit = self.op.state.commit

        def concurrent_ack(*args, **kwargs):
            self.ack(self.r)
            return commit(*args, **kwargs)

        with patch.object(self.op.state, "commit", side_effect=concurrent_ack):
            result = self.op.provider_call("supervision.tick", {})
        self.assertEqual(result.code, "revision_conflict")
        self.assertIsNone(self.pending(self.o))
        self.assertEqual(self.tick(125)["pending"], 0)

    def test_manual_mode_suppresses_relay_but_keeps_source(self):
        self.send("r")
        self.tick(120)
        self.ok(self.r, "watch.mode", enabled=False)
        self.assertEqual(self.tick(125)["held"], 1)
        self.assertIsNone(self.pending(self.o))
        self.assertIsNotNone(self.pending(self.r))
        self.ok(self.r, "watch.mode", enabled=True)
        self.assertEqual(self.tick(1000)["pending"], 1)
        self.assertIsNone(self.pending(self.o))
        self.assertEqual(self.tick(1120)["overdue"], 1)
        self.assertIsNotNone(self.pending(self.o))

    def assign(self, owner="o", pr=7, issue=42):
        self.ok(
            self.op,
            "scheduler.observe",
            pr=pr,
            generation=1,
            state="open",
            issues=[issue],
            branch="topic",
            head="a" * 40,
        )
        request = {"owner": owner, "request": "assignment-" + owner}
        self.ok(self.c, "scheduler.reserve", **request, terminal="land", prs=[pr])
        self.ok(self.c, "scheduler.dispatch", **request)

    def test_assignment_stalls_after_ack_and_individual_timers_survive_quiet_off(self):
        self.assign()
        self.ack(self.o)
        self.assertEqual(self.tick(0)["runnable"], 1)
        self.assertEqual(self.tick(1799)["stalled"], 0)
        self.ok(self.o, "protocol.complete", generation=1, digest="a" * 40)
        status = self.tick(1800)
        self.assertEqual(status["stalled"], 1)
        self.assertEqual(status["stalls"][0]["supervisor"], "c")
        self.assertFalse(status["quiet_due"])
        self.ack(self.c)
        self.assertEqual(self.tick(3600)["stalls"][0]["supervisor"], "d")
        self.assertEqual(self.pending(self.d).signal.reason, "supervision.stall")
        self.assertEqual(self.tick(5400)["operator_stalls"], 1)
        self.ok(
            self.op,
            "scheduler.observe",
            pr=7,
            generation=2,
            state="open",
            issues=[42],
            branch="topic",
            head="b" * 40,
        )
        self.assertEqual(self.tick(5401)["stalled"], 0)
        self.assertIsNone(self.pending(self.d))
        self.assertEqual(self.tick(7200)["stalled"], 0)

    def test_quiet_alert_backoff_independent_lane_progress_and_coalescing(self):
        self.assertEqual(
            self.o.call("supervision.quiet", {"minutes": 5}).code, "role_denied"
        )
        self.assertEqual(
            self.op.call("supervision.quiet", {"minutes": 4}).code, "invalid_input"
        )
        self.ok(self.d, "supervision.quiet", minutes=5)
        self.tick(0)
        self.assertFalse(self.tick(900)["quiet_due"])
        self.assign()
        self.ack(self.o)
        self.tick(900)
        self.tick(1200)
        self.assertEqual(self.pending(self.d).signal.reason, "supervision.quiet")
        self.ack(self.d)
        self.ack(self.c)
        self.tick(1499)
        self.assertIsNone(self.pending(self.d))
        self.tick(1500)
        self.assertEqual(self.pending(self.d).signal.reason, "supervision.stall")
        self.ack(self.d)
        self.tick(1800)
        self.assertIsNone(self.pending(self.d))
        # The operator alarm remains visible without additional director mail.
        self.assertEqual(self.tick(1801)["operator_stalls"], 1)
        self.ok(self.op, "control.hold", lane="ops", token="pause")
        self.assertEqual(self.tick(2000)["runnable"], 0)
        self.ok(self.op, "control.release", lane="ops", token="pause")
        self.assertFalse(self.tick(3600)["quiet_due"])
        self.ok(self.d, "supervision.quiet", minutes=None)
        self.tick(3601)
        self.assertEqual(self.tick(4000)["stalled"], 0)

    def test_progress_in_one_assignment_does_not_hide_another(self):
        self.ok(self.op, "supervision.quiet", minutes=5)
        self.assign()
        other = self.bind(self.c, "second", "owner")
        self.assign("second", 8, 43)
        self.ack(self.o)
        self.ack(other)
        self.tick(0)
        self.at(299)
        task = self.ok(
            other,
            "effect.prepare",
            kind="push",
            pr=8,
            target="repo",
            revision="revision",
            fingerprint="digest",
        )
        self.ok(
            other,
            "effect.reconcile",
            key=task["key"],
            attempt=task["attempt"],
            outcome="done",
            evidence="proof",
        )
        health = self.tick(300)
        self.assertEqual([s["seat"] for s in health["stalls"]], ["o"])
        self.assertFalse(health["quiet_due"])
        self.assertIsNone(self.pending(self.d))

    def test_ruler_wait_ends_at_deadline_and_review_wait_follows_the_reader(self):
        self.assign()
        self.bind(self.d, "ru", "ruler", pr=7)
        self.ok(self.op, "supervision.quiet", minutes=5)
        self.ack(self.o)
        pending = self.ok(
            self.o,
            "decision.ask",
            owner="o",
            ruler="ru",
            pr=7,
            head="a" * 40,
            revision=1,
            kind="ruling",
            question="q",
            ref="PR7",
            seconds=600,
        )
        self.tick(0)
        self.assertEqual([s["seat"] for s in self.tick(300)["stalls"]], ["ru"])
        self.assertEqual(self.tick(600)["stalled"], 0)
        self.assertEqual([s["seat"] for s in self.tick(900)["stalls"]], ["o"])
        self.ok(self.o, "decision.close", id=pending["id"], ref="checked")
        self.bind(self.o, "i", "implementer")
        self.ok(
            self.o, "review.plan", pr=7, head="a" * 40, implementer="i", reviewer="r"
        )
        self.tick(901)
        self.assertEqual([s["seat"] for s in self.tick(1201)["stalls"]], ["r"])
        self.ok(self.r, "review.attest", pr=7, head="a" * 40, verdict="approved")
        self.assertEqual(self.tick(1202)["stalled"], 0)

    def test_directive_read_is_progress_but_wake_ack_is_not(self):
        self.ok(self.op, "supervision.quiet", minutes=5)
        order = self.ok(self.d, "board.accept", board=2, comment=4, lane="ops")
        self.ack(self.c)
        self.assertEqual(self.tick(0)["runnable"], 1)
        health = self.tick(300)
        self.assertTrue(health["quiet_due"])
        self.assertEqual(self.pending(self.d).signal.reason, "supervision.stall")
        self.ack(self.d)
        self.assertIsNone(self.pending(self.d))
        self.ok(self.c, "board.read", order=order["order"])
        self.assertEqual(self.tick(301)["runnable"], 0)
        self.assertFalse(self.tick(1000)["quiet_due"])

    def test_only_fresh_pending_ci_suspends_a_completed_review(self):
        def refresh(second, generation, ci):
            self.at(second)
            row = {
                "pr": 7,
                "generation": generation,
                "branch": "topic",
                "head": "a" * 40,
                "state": "open",
                "issues": [42],
                "signals": {
                    "ci": ci,
                    "mergeable": "MERGEABLE",
                    "decision": None,
                    "signoff": False,
                    "discussion": "same",
                },
            }
            payload = {
                "started_ms": self.time.return_value // 1_000_000,
                "source": "forge",
                "generation": generation,
                "rows": [row],
            }
            result = self.op.provider_call("scheduler.sync", payload)
            self.assertEqual(result.exit_code, 0, result)

        refresh(0, 1, "PENDING")
        intent = {"owner": "o", "request": "work"}
        self.ok(self.c, "scheduler.reserve", **intent, terminal="land", prs=[7])
        self.ok(self.c, "scheduler.dispatch", **intent)
        self.bind(self.o, "i", "implementer")
        self.ok(
            self.o, "review.plan", pr=7, head="a" * 40, implementer="i", reviewer="r"
        )
        self.ok(self.r, "review.attest", pr=7, head="a" * 40, verdict="approved")

        self.assertEqual(self.tick(1)["runnable"], 0)
        self.assertEqual(self.tick(121)["runnable"], 1)
        refresh(125, 2, "PENDING")
        self.assertEqual(self.tick(126)["runnable"], 0)
        refresh(127, 3, "FAILURE")
        self.assertEqual(self.tick(128)["runnable"], 1)

    def test_external_wait_is_scoped_bounded_and_does_not_hide_delivery(self):
        self.assign()
        self.tick(0)
        request = {"request": "approval-1", "minutes": 40, "reason": "approval"}
        expiry = self.ok(self.o, "supervision.defer", **request)
        self.assertEqual(self.tick(1800)["deferred"], 1)
        self.assertEqual(self.tick(1801)["stalled"], 0)
        self.assertEqual(self.pending(self.o).signal.reason, "scheduler.assigned")
        self.assertEqual(self.pending(self.c).signal.reason, "supervision.overdue")
        self.assertEqual(self.ok(self.o, "supervision.defer", **request), expiry)
        self.assertEqual(
            self.c.call("supervision.resume", {"request": "approval-1"}).code,
            "supervision.wrong_wait",
        )
        self.assertEqual(self.tick(2400)["runnable"], 1)
        self.assertEqual(self.tick(2401)["stalled"], 0)
        self.assertEqual(
            self.o.call("supervision.defer", request).code, "intent_superseded"
        )
        self.ok(self.o, "supervision.defer", **{**request, "request": "approval-2"})
        self.ok(
            self.op,
            "scheduler.observe",
            pr=7,
            generation=2,
            state="open",
            issues=[42],
            branch="topic",
            head="b" * 40,
        )
        self.assertEqual(self.tick(2410)["deferred"], 0)
        self.ok(self.o, "supervision.defer", **{**request, "request": "approval-3"})
        self.ok(self.o, "supervision.resume", request="approval-3")
        self.assertEqual(self.tick(2415)["runnable"], 1)

    def test_progress_hook_ignores_sparse_migration_records(self):
        from types import SimpleNamespace

        from aos.core.api import Actor, Context
        from aos.plugins.supervision import project

        ctx = Context(Actor("operator", "local", "operator"), 1, lambda _: (0, None))
        for key, value in {
            "board/a": {"read": False},
            "board/b": {"lane": "ops"},
            "review/7/result/r": {"verdict": "approved"},
            "effect/old": ["pending"],
            "assignment/old": {"phase": "released"},
            "decision/q": {"status": "pending"},
            "scheduler/pr/7": {"head": "a" * 40},
        }.items():
            ctx.put(key, value)
        before = ctx.changes.copy()
        project(ctx, SimpleNamespace(name="migration.apply"), None, {})
        self.assertEqual(ctx.changes, before)

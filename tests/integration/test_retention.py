"""Prove compaction preserves execution fences, author scope and landed guards."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

import msgspec

from aos.core.api import Caller
from aos.sdk import connect

HEAD = "a" * 40


class Retention(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.path = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.op = self.stack.enter_context(connect(self.path, history=True))
        self.d = self.bind(self.op, "director", "d")
        self.o = self.bind(self.d, "owner", "o")
        self.i = self.bind(self.o, "implementer", "i")
        self.r = self.bind(self.o, "reviewer", "r")
        self.plan = {"pr": 7, "head": HEAD, "implementer": "i", "reviewer": "r"}
        self.ok(self.o, "review.plan", **self.plan)

    def ok(self, actor, op, **payload):
        result = actor.call(op, payload)
        self.assertEqual(result.exit_code, 0, result)
        return result.data

    def bind(self, parent, role, name, identity=None):
        execution = "exec-" + name
        self.ok(
            parent,
            "seat.bind",
            seat=name,
            role=role,
            execution=execution,
            identity=identity or name,
            parent=None if parent is self.op else parent.caller.seat,
        )
        return self.stack.enter_context(connect(self.path, Caller(name, execution)))

    def test_retirement_preserves_independence_and_both_fences(self):
        target = {"seats": ["i"]}
        self.assertEqual(self.d.call("retention.preview", target).code, "role_denied")
        self.assertEqual(
            self.op.call("retention.preview", target).code, "retention.not_retired"
        )
        self.ok(self.i, "protocol.complete", generation=1, digest=HEAD)
        self.ok(self.o, "seat.retire", seat="i", execution="exec-i")
        self.assertEqual(
            self.op.call("retention.preview", {"pr": 7}).code,
            "retention.merge_required",
        )
        before = self.op.state.describe()
        preview = self.ok(self.op, "retention.preview", **target)
        self.assertEqual(self.op.state.describe(), before)
        self.assertEqual(preview["resources"], 2)
        self.assertLess(preview["after_bytes"], preview["before_bytes"])
        self.assertEqual(
            self.op.call("retention.apply", {**target, "digest": "wrong"}).code,
            "retention.stale_preview",
        )
        self.assertEqual(self.op.state.describe(), before)
        params = {**target, "digest": preview["digest"]}
        self.assertEqual(self.o.call("retention.apply", params).code, "role_denied")
        self.assertEqual(self.ok(self.op, "retention.apply", **params), preview)
        self.assertEqual(self.op.call("retention.apply", params).code, "duplicate")
        self.assertEqual(
            self.ok(self.op, "retention.preview", **target)["resources"], 0
        )
        self.op.store.history.clear()
        self.assertIsNone(self.op.state.read("protocol/exec-i")[1])
        self.bind(self.o, "reviewer", "other", "i")
        self.assertEqual(
            self.o.call("review.plan", {**self.plan, "reviewer": "other"}).code,
            "review.independent_reader_required",
        )
        for execution, route in (("exec-i", "unused"), ("unused", "exec-i")):
            self.assertEqual(
                self.o.call(
                    "seat.bind",
                    {
                        "seat": "new",
                        "role": "reviewer",
                        "identity": "new",
                        "parent": "o",
                        "execution": execution,
                        "route": route,
                    },
                ).code,
                "seat.receiver_in_use_or_fenced",
            )

    def test_landing_requires_confirmation_and_wake_ack(self):
        m = self.bind(self.d, "merger", "m")
        target = {"pr": 7}
        pr = {**target, "head": HEAD}
        self.ok(self.r, "review.attest", **pr, verdict="approved")
        self.ok(self.o, "landing.enqueue", **pr, issue=42)
        self.ok(self.d, "landing.claim", **pr, merger="m", execution="exec-m")
        self.ok(m, "landing.begin", **pr, generation=1)
        self.ok(self.d, "seat.retire", seat="m", execution="exec-m")
        self.ok(
            self.d,
            "landing.reconcile",
            **pr,
            generation=1,
            outcome="merged",
            merge_sha="b" * 40,
        )
        self.assertEqual(
            self.op.call("retention.preview", target).code, "retention.merge_required"
        )
        self.ok(
            self.op,
            "scheduler.observe",
            **pr,
            state="merged",
            branch="feature",
            generation=1,
            issues=[42],
        )
        self.assertEqual(
            self.op.call("retention.preview", target).code, "retention.pending"
        )
        for seat in ("r", "d", "o", "m"):
            scope = "seat/" + seat
            for _ in range(8):
                delivery = self.op.store.wait(scope)
                if not delivery:
                    break
                self.op.store.ack(scope, delivery.id)
        summary = self.ok(self.op, "retention.preview", **target)
        self.assertLess(summary["after_bytes"], summary["before_bytes"])
        self.ok(self.op, "retention.apply", **target, digest=summary["digest"])
        self.assertIsNone(self.op.state.read("review/7/result/r")[1])
        proof = msgspec.json.decode(self.op.state.read("retention/pr/7")[1])
        self.assertEqual(proof["authors"], ["i", "o"])
        self.assertEqual(proof["issues"], [42])
        self.assertEqual(proof["results"], {"r": "approved"})
        self.assertEqual(
            self.o.call("landing.enqueue", {**pr, "issue": 42}, round="again").code,
            "landing.already_landed",
        )

    def test_automatic_cleanup_respects_the_window_and_stops_after_compaction(self):
        from unittest.mock import patch

        from aos.plugins.retention.maintenance import WINDOW_MS

        self.ok(self.i, "protocol.complete", generation=1, digest=HEAD)
        self.ok(self.o, "seat.retire", seat="i", execution="exec-i")
        ended = msgspec.json.decode(self.op.state.read("execution/exec-i")[1])[
            "ended_ms"
        ]
        self.assertEqual(self.op.call("retention.sweep", {}).code, "provider_required")
        self.assertEqual(
            self.op.provider_call("retention.sweep", {}).data["changed"], 0
        )
        with patch(
            "aos.core.engine.time_ns", return_value=(ended + WINDOW_MS) * 1_000_000
        ):
            first = self.op.provider_call("retention.sweep", {})
            self.assertEqual(first.data["changed"], 1)
            self.assertEqual(
                self.op.provider_call("retention.sweep", {}).code, "unchanged"
            )
        self.assertIsNone(self.op.state.read("protocol/exec-i")[1])
        self.assertTrue(self.op.state.read("execution/exec-i")[1])

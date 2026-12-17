"""A small cross-plugin scenario, using only the public authority API."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from aos.core.api import Caller, Hook
from aos.core.watcher import client
from aos.sdk import connect
from tests.integration.support import until

HEAD = "a" * 40


class Fleet(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.operator = self.stack.enter_context(connect(self.root, history=True))
        self.director = self.bind(self.operator, "director", "d")

    def bind(self, supervisor, role, name, identity=None, *, lane=None):
        parent = supervisor.caller.seat if role != "director" else None
        execution = "exec-" + name
        result = supervisor.call(
            "seat.bind",
            {
                "role": role,
                "seat": name,
                "execution": execution,
                "identity": identity or name,
                "parent": parent,
                "lane": lane,
            },
        )
        self.assertEqual(result.code, "committed", result)
        return self.stack.enter_context(
            connect(self.root, Caller(name, execution), history=True)
        )

    def test_projection_cannot_rewrite_domain_state_or_emit_wakes(self):
        for action in (
            lambda ctx: ctx.delete("seat/d"),
            lambda ctx: ctx.notify("seat/d", "bad", "seat/d"),
        ):
            hooks = self.operator.registry.hooks
            hooks.append(
                Hook(
                    "test", "*", "project", lambda ctx, *_, fn=action: fn(ctx), "test/"
                )
            )
            try:
                result = self.operator.call("control.hold", {"token": "x"})
                self.assertEqual(result.code, "hook_mutation")
                self.assertTrue(self.operator.state.read("seat/d")[1])
            finally:
                hooks.pop()

    def test_new_head_independence_then_grant_and_reconcile(self):
        owner = self.bind(self.director, "owner", "o")
        self.bind(owner, "implementer", "i")
        reviewer = self.bind(owner, "reviewer", "r")
        merger = self.bind(self.director, "merger", "m")
        plan = {"pr": 7, "head": HEAD, "implementer": "i", "reviewer": "r"}
        self.assertEqual(owner.call("review.plan", plan).code, "committed")
        self.assertEqual(
            owner.call("seat.retire", {"seat": "i", "execution": "exec-i"}).code,
            "committed",
        )
        self.bind(owner, "reviewer", "other", "i")
        self.assertEqual(
            owner.call("review.plan", {**plan, "reviewer": "other"}).code,
            "review.independent_reader_required",
        )
        verdict = reviewer.call(
            "review.attest", {"pr": 7, "head": HEAD, "verdict": "approved"}
        )
        self.assertEqual(verdict.outcome, "pending")
        self.assertEqual(owner.store.wait("seat/o").signal.root, verdict.trace)
        self.assertEqual(
            owner.call("landing.enqueue", {"pr": 7, "head": HEAD, "issue": 42}).code,
            "committed",
        )
        claim = {"pr": 7, "head": HEAD, "merger": "m", "execution": "exec-m"}
        self.assertEqual(self.director.call("landing.claim", claim).code, "committed")
        self.assertEqual(
            self.director.call("landing.claim", claim).code, "verify_existing_grant"
        )
        begin = {"pr": 7, "head": HEAD, "generation": 1}
        self.assertEqual(merger.call("landing.begin", begin).code, "committed")
        self.director.call("seat.retire", {"seat": "m", "execution": "exec-m"})
        self.assertEqual(merger.call("landing.begin", begin).code, "stale_execution")
        outcome = self.director.call(
            "landing.reconcile", {**begin, "outcome": "merged", "merge_sha": "b" * 40}
        )
        self.assertEqual(outcome.code, "committed")

    def test_repair_and_trace_after_unrelated_writes(self):
        hold = self.operator.call("control.hold", {"token": "t"})
        before = self.operator.state.describe()
        preview = self.operator.plan("control.release", {"token": "t"})
        self.assertEqual(preview.code, "preview")
        self.assertEqual(self.operator.state.describe(), before)
        self.assertEqual(
            self.operator.apply({**preview.data, "resources": []}).code, "plan_changed"
        )
        self.director.call("board.accept", {"board": 7, "comment": 8, "lane": "ops"})
        self.assertEqual(self.operator.apply(preview.data).code, "committed")
        self.assertEqual(self.operator.apply(preview.data).code, "duplicate")
        self.assertEqual(self.operator.state.receipt(hold.key), (hold.rev, None, None))
        self.assertEqual(
            self.operator.call("control.hold", {"token": "t"}).code, "intent_superseded"
        )
        trace = self.operator.store.history.trace(str(hold.trace))
        self.assertEqual(len(trace["events"]), 3)
        self.operator.store.history.clear()
        self.assertIsNotNone(self.director.store.wait("lane/ops"))

    def test_protocol_retry_does_no_state_write(self):
        params = {"generation": 1, "digest": HEAD}
        self.assertEqual(
            self.director.call("protocol.complete", params).code, "committed"
        )
        changes = self.director.store.db.total_changes
        self.assertEqual(
            self.director.call("protocol.complete", params).code, "unchanged"
        )
        self.assertEqual(self.director.call("protocol.current", {}).data, params)
        self.assertEqual(self.director.store.db.total_changes, changes)

    def test_reassignment_replaces_only_that_subject(self):
        owner = self.bind(self.director, "owner", "o")
        self.bind(owner, "implementer", "i")
        original = self.bind(owner, "reviewer", "r")
        other = self.bind(owner, "reviewer", "r2")
        plan = {"pr": 7, "head": HEAD, "implementer": "i", "reviewer": "r"}
        owner.call("review.plan", plan)
        old = original.store.wait("seat/r", original.caller)
        owner.call("review.plan", {**plan, "pr": 70})
        owner.call("review.plan", {**plan, "reviewer": "r2"})
        self.assertEqual(
            original.store.wait("seat/r", original.caller).signal.subject, "review/70"
        )
        self.assertEqual(
            original.store.ack("seat/r", old.id, original.caller), "unchanged"
        )
        new = other.store.wait("seat/r2", other.caller)
        self.assertEqual(new.signal.subject, "review/7")
        self.assertNotEqual(old.id, new.id)

    def test_alternate_board_cannot_commit_a_bad_result(self):
        from dataclasses import replace
        from unittest.mock import patch

        from aos import bundle
        from aos.core.api import encode

        def broken(ctx, params):
            ctx.put("board/demo", {"lane": params.lane})
            return {"order": "demo", "unexpected": True}

        board = bundle.registry().plugins["board"]
        alternate = replace(
            board,
            id="test-board",
            operations=tuple(
                replace(op, plan=broken) if op.name == "board.accept" else op
                for op in board.operations
            ),
        )
        config = bundle.registry().describe()["config"]
        config["slots"]["board"] = alternate.id
        raw = encode(config)
        self.addCleanup(bundle.registry.cache_clear)
        with patch.object(bundle, "bundled", (*bundle.bundled, alternate)):
            directory = self.root / "alternate"
            with connect(directory, config=raw) as operator:
                result = operator.call(
                    "seat.bind",
                    {
                        "seat": "d",
                        "execution": "e",
                        "identity": "a",
                        "role": "director",
                    },
                )
                self.assertEqual(result.code, "committed")
            with connect(directory, Caller("d", "e"), config=raw) as director:
                before = director.state.describe()
                result = director.call(
                    "board.accept", {"board": 7, "comment": 42, "lane": "deploy"}
                )
                self.assertEqual(result.code, "invalid_plugin_result")
                self.assertEqual(director.state.describe(), before)
                self.assertIsNone(director.store.wait("lane/deploy"))
            with connect(directory, Caller("d", "e")) as default:
                self.assertEqual(
                    default.call("protocol.current", {}).code, "writer_pin_mismatch"
                )

    def test_idle_lanes_and_unchanged_head_receive_work(self):
        lanes = ("platform", "deploy")
        for lane in lanes:
            self.bind(self.director, "coordinator", lane, lane=lane)
        owner = self.bind(self.director, "owner", "o")
        self.bind(owner, "implementer", "i")
        reviewer = self.bind(owner, "reviewer", "r")
        plan = {"pr": 7, "head": HEAD, "implementer": "i", "reviewer": "r"}
        self.assertEqual(owner.call("review.plan", plan).code, "committed")

        def wait(scope, seat):
            return client.wait(
                self.root, scope, 5, {"seat": seat, "execution": "exec-" + seat}
            )["delivery"]

        client.ensure(self.root)
        try:
            with ThreadPoolExecutor(3) as pool:
                first = {
                    lane: pool.submit(wait, "lane/" + lane, lane) for lane in lanes
                }
                verdict = pool.submit(wait, "seat/o", "o")
                until(lambda: client.status(self.root).get("waiting") == 3)
                for comment, lane in enumerate(lanes * 2, 1):
                    result = self.director.call(
                        "board.accept", {"board": 7, "comment": comment, "lane": lane}
                    )
                    self.assertEqual(result.outcome, "pending")
                result = reviewer.call(
                    "review.attest", {"pr": 7, "head": HEAD, "verdict": "approved"}
                )
                self.assertEqual(result.outcome, "pending")
                signal = verdict.result()["signal"]
                self.assertEqual(
                    (signal["reason"], signal["subject"]),
                    ("review.attested", "review/7"),
                )
                for index, lane in enumerate(lanes, 1):
                    scope = "lane/" + lane
                    delivery = first[lane].result()
                    for comment in (index, index + 2):
                        if comment != index:
                            delivery = wait(scope, lane)
                        self.assertEqual(
                            delivery["signal"]["subject"], f"board/comment-7-{comment}"
                        )
                        self.assertEqual(
                            self.operator.store.ack(
                                scope,
                                UUID(delivery["id"]),
                                Caller(lane, "exec-" + lane),
                            ),
                            "acked",
                        )
                    self.assertIsNone(self.operator.store.wait(scope))
        finally:
            client.request(self.root, "stop")
            until(lambda: client.status(self.root)["state"] == "off")

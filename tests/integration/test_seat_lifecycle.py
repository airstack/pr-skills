"""Exercise managed receiver lifecycles without a provider or background worker."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.bundle import registry
from aos.core import enrollment
from aos.core.api import Caller
from aos.plugins import decode
from aos.sdk import connect


class Lifecycle(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, AOS_HOST_FILE=str(base / "host")))
        enrollment.host(create=True)
        self.root = base / "repo" / "aos"
        subprocess.run(["git", "init", "-q", "--bare", self.root.parent], check=True)
        enrollment.initialize(self.root, "example/project", "node", registry(), decode)
        self.op = self.enterContext(connect(self.root))
        self.ok(self.op, "seat.bind", **self.binding("d", role="director", parent=None))
        self.root_actor = self.session("d")
        self.time = self.enterContext(patch("aos.core.engine.time_ns"))
        self.time.return_value = 1_800_000_000 * 10**9

    def session(self, seat):
        return self.enterContext(connect(self.root, Caller(seat, "e-" + seat)))

    def ok(self, actor, op, **params):
        reply = actor.call(op, params)
        self.assertEqual(reply.exit_code, 0, reply)
        return reply.data

    def binding(self, seat, *, role="designer", parent="d", **scope):
        return {
            "seat": seat,
            "identity": seat,
            "role": role,
            "execution": "e-" + seat,
            "parent": parent,
            "route": "thread-" + seat,
            "routing_verified": True,
            **scope,
        }

    def retire(self, seat):
        self.ok(
            self.root_actor,
            "seat.retire",
            seat=seat,
            execution="e-" + seat,
            evidence="shutdown",
        )

    def test_parent_retires_children_and_inventory_shows_lane_hold(self):
        self.ok(
            self.root_actor,
            "seat.bind",
            **self.binding("c", role="coordinator", lane="deploy"),
        )
        lane = self.session("c")
        self.ok(lane, "seat.bind", **self.binding("o", role="owner", parent="c"))
        self.ok(self.op, "control.hold", lane="deploy", token="parked")
        rows = self.ok(lane, "seat.inventory")["seats"]
        self.assertEqual([x["seat"] for x in rows], ["c", "o"])
        self.assertEqual(rows[1]["paused"], {"lane/deploy": "parked"})
        self.ok(self.op, "control.release", lane="deploy", token="parked")
        self.assertEqual(self.ok(lane, "seat.inventory")["seats"][1]["paused"], {})
        # Supply the same complete empty inventory a managed scheduler requires.
        result = self.op.provider_call(
            "scheduler.sync",
            {
                "source": "example",
                "generation": 1,
                "started_ms": self.time.return_value // 10**6,
                "rows": [],
            },
        )
        self.assertEqual(result.exit_code, 0, result)
        intent = {"owner": "o", "request": "work"}
        self.ok(lane, "scheduler.reserve", **intent, issues=[42], terminal="build")
        self.ok(lane, "scheduler.dispatch", **intent)
        owner = self.session("o")
        self.ok(
            owner,
            "seat.bind",
            **self.binding("r", role="reviewer", parent="o", issue=42),
        )
        retire = {
            "seat": "o",
            "execution": "e-o",
            "evidence": "settled",
            "release_request": "work",
        }
        self.assertEqual(lane.call("seat.retire", retire).code, "seat.active_children")
        reader = {"seat": "r", "execution": "e-r"}
        self.assertEqual(
            owner.call("seat.retire", reader).code, "seat.shutdown_required"
        )
        self.ok(owner, "seat.retire", **reader, evidence="finished")
        self.assertEqual(
            lane.call("seat.retire", {**retire, "release_request": "other"}).code,
            "scheduler.stale_request",
        )
        self.assertEqual(self.ok(self.op, "issue.inspect", issue=42)["owner"], "o")
        self.ok(lane, "seat.retire", **retire)
        self.assertIsNone(self.ok(self.op, "issue.inspect", issue=42)["owner"])
        self.assertEqual(
            [x["seat"] for x in self.ok(lane, "seat.inventory")["seats"]], ["c"]
        )
        ended = self.ok(lane, "seat.inventory", retired=True)["seats"][1:]
        self.assertEqual([x["state"] for x in ended], ["retired", "retired"])
        self.assertTrue(all(x["ended_ms"] and not x["request"] for x in ended))

    def test_retire_keeps_other_control_recipients_without_escalating(self):
        self.ok(self.root_actor, "seat.bind", **self.binding("other"))
        self.ok(self.op, "control.hold", token="pause")
        self.ok(self.op, "control.release", token="pause")
        d = self.root_actor
        copy = d.store.wait("@self", d.caller)
        self.assertEqual(copy.signal.reason, "control.released")
        self.time.return_value += 125 * 10**9
        self.assertEqual(
            self.op.provider_call("supervision.tick", {}).data["overdue"], 2
        )
        self.retire("other")
        self.assertEqual(d.store.ack(None, copy.id, d.caller), "acked")
        self.assertIsNone(d.store.wait("@self", d.caller))
        for n in (300, 1200):
            self.time.return_value += n * 10**9
            data = self.op.provider_call("supervision.tick", {}).data
            self.assertEqual((data["overdue"], data["operator_due"]), (0, 0))
            self.assertIsNone(d.store.wait("@self", d.caller))
        self.assertEqual(d.store.counts(), {})
        self.assertEqual(
            d.store.db.execute("SELECT count(*) FROM fact").fetchone()[0], 0
        )

    def test_ack_before_or_after_permanent_retirement_does_not_leak(self):
        d = self.root_actor
        for sid in ("early", "late"):
            self.ok(d, "seat.bind", **self.binding(sid))
            child = self.session(sid)
            self.ok(
                child,
                "inbox.send",
                target="d",
                subject="query",
                message=sid,
                notify_ack=True,
            )
            self.ok(d, "inbox.read", message=sid)
            if sid == "late":
                self.retire(sid)
            self.ok(d, "inbox.ack", messages=[sid])
            if sid == "early":
                wake = child.store.wait("@self", child.caller)
                self.assertEqual(wake.signal.reason, "inbox.acknowledged")
                self.retire(sid)
            self.assertEqual(d.store.counts(), {})

    def test_keyed_membership_tracks_only_current_recipients(self):
        d = self.root_actor
        self.ok(
            d,
            "inbox.send",
            target="fleet",
            subject="update",
            message="m",
            key="note",
            body="x" * 16384,
        )
        for index in range(6):
            sid = f"seat-{index}-" + "x" * 54
            self.ok(d, "seat.bind", **self.binding(sid))
            self.assertEqual(
                self.ok(d, "inbox.status", message="m")["counts"], {"pending": 2}
            )
            self.retire(sid)
        self.assertEqual(
            self.ok(d, "inbox.status", message="m")["counts"], {"pending": 1}
        )
        self.assertEqual(d.store.counts(), {"seat": 1})
        self.ok(d, "inbox.clear", message="m")
        self.assertEqual(d.store.counts(), {})

    def test_launch_checks_target_scope_and_leaves_unrelated_work_alone(self):
        d = self.root_actor
        for field, value in (
            ("issue", 9),
            ("pr", 23),
            ("seat", "child"),
            ("lane", "blue"),
        ):
            with self.subTest(field=field):
                hold = {"token": field, field: value, "action": "launch"}
                self.ok(self.op, "control.hold", **hold)
                before = d.state.describe()
                result = d.call(
                    "seat.bind", self.binding("child", issue=9, pr=23, lane="blue")
                )
                self.assertEqual(result.code, field + "_held")
                self.assertEqual(d.state.describe(), before)
                self.ok(
                    d,
                    "seat.bind",
                    **self.binding("other-" + field, issue=10, pr=24, lane="green"),
                )
                self.ok(self.op, "control.release", **hold)
        self.ok(d, "seat.bind", **self.binding("child", issue=9, pr=23, lane="blue"))

    def test_batch_retirement(self):
        import json

        from click.testing import CliRunner

        from aos.cli import cli

        self.enterContext(patch.dict(os.environ, AOS_SEAT="", AOS_EXECUTION=""))
        self.ok(self.root_actor, "seat.bind", **self.binding("c", role="coordinator"))
        self.ok(
            self.session("c"),
            "seat.bind",
            **self.binding("o", role="owner", parent="c"),
        )
        self.ok(self.root_actor, "seat.bind", **self.binding("other"))

        def batch(execution="e-o", *flags, expected=0):
            result = CliRunner().invoke(
                cli,
                [
                    "--repo-root",
                    str(self.root.parent),
                    "--operator",
                    "--raw-json",
                    "seat",
                    "retire-batch",
                    "--pair",
                    "c",
                    "e-c",
                    "--pair",
                    "o",
                    execution,
                    "--evidence",
                    "checked",
                    *flags,
                ],
                catch_exceptions=False,
            )
            self.assertEqual(result.exit_code, expected, result.output)
            data = json.loads(result.stdout)
            return [
                (row["seat"], row["code"]) for row in data.get("data", data)["seats"]
            ]

        self.assertEqual(batch(), [("o", "eligible"), ("c", "eligible")])
        self.assertEqual(batch("e-o", "--confirm-shutdown", "--dry-run"), batch())
        self.assertEqual(
            batch("old", "--confirm-shutdown", expected=1),
            [("o", "stale_execution"), ("c", "seat.active_children")],
        )
        self.assertTrue(self.ok(self.op, "seat.status", seat="o")["active"])
        self.assertEqual(
            batch("e-o", "--confirm-shutdown"), [("o", "retired"), ("c", "retired")]
        )
        self.assertTrue(self.ok(self.op, "seat.status", seat="other")["active"])
        self.assertFalse(self.ok(self.op, "seat.status", seat="c")["active"])
        self.assertEqual(
            dict(batch("e-o", "--confirm-shutdown"))["o"], "seat_already_retired"
        )

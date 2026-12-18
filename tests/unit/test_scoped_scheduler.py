"""Scheduling and attention use the same snapshot and fake clock."""

import unittest

from aos.plugins.scoped.decisions import prepare
from aos.plugins.scoped.scheduler import STALL, schedule


def pull(pr=1, **fields):
    return {
        "pr": pr,
        "head": "abc",
        "target": "main",
        "paths": [],
        "ready_at": 0,
        "updated": 0,
        "draft": False,
        "conflict": False,
        "findings": [],
        "signoff": True,
        "tests": "passed",
        "openings": {},
    } | fields


def decision(action, **fields):
    return prepare(dict(action=action, **fields), [], 0, "setter")


class Schedule(unittest.TestCase):
    def test_corrected_head_returns_to_review_scheduler_once(self):
        check = {"reader": "r", "kind": "regular", "next": "Resume r if available"}
        item = pull(
            owner="owner",
            findings=["url"],
            signoff=False,
            openings={"regular": 1},
            rechecks=[check],
        )
        notice = schedule([item], [], now=2)[0]["attention"][0]
        self.assertEqual(notice["recipient"], "owner")
        self.assertEqual(notice["next"], check["next"])
        item["active"] = [["r", "regular"]]
        self.assertFalse(schedule([item], [], now=3)[0]["attention"])

    def test_unassigned_draft_stalls_without_requesting_review(self):
        draft = pull(draft=True)
        row = schedule([draft], [], now=0)[0]
        self.assertFalse(row["attention"])
        self.assertEqual(row["next_at"], STALL)
        stalled = schedule([draft], [], now=STALL)[0]
        self.assertIn("Stalled", stalled["attention"][0]["summary"])

    def test_order_by_last_write_and_live_pause_notice(self):
        records = [
            decision("priority", pr=1, priority=3),
            decision("plan", pr=1, priority=0),
            decision("priority", pr=1, priority=2),
            decision("pause", pr=1, until=55),
        ]
        result = schedule([pull()], records, now=5)[0]
        self.assertEqual(result["priority"], 2)
        notice = result["attention"][0]
        self.assertEqual(notice["priority"], 0)
        self.assertIsNone(notice["recipient"])
        self.assertNotIn("deferred_until", notice)
        self.assertNotEqual(
            notice["id"], schedule([pull()], records, now=55)[0]["attention"][0]["id"]
        )

    def test_stale_request_and_rejected_front_yield_to_live_request(self):
        rows = [pull(n, repo="org/repo", head="a" * 40) for n in (1, 2, 3)]
        records = [decision("assign", role="landing", owner="lander", until=300)]
        for n in (1, 2, 3):
            records.append(
                decision(
                    "queue",
                    pr=n,
                    repo="org/repo",
                    target="main",
                    method="merge",
                    auto=True,
                    owner="lander",
                    head=("b" if n == 1 else "a") * 40,
                )
            )
        records.append(decision("dequeue", pr=2))
        result = schedule(rows, records, now=20)
        self.assertEqual([r["queue_position"] for r in result], [None, None, 1])
        self.assertIn("aos pr merge 3", result[2]["attention"][0]["next"])

    def test_failed_front_releases_independent_work_per_target(self):
        rows = [
            pull(5),
            pull(4, target="release"),
            pull(3),
            pull(2),
            pull(1, tests="failed"),
        ]
        records = [
            decision("plan", pr=2, depends=[1]),
            decision("priority", pr=5, priority=0),
        ]
        ordered = schedule(rows, records, now=10)
        self.assertEqual(
            [(r["pr"], r["position"]) for r in ordered],
            [(5, 1), (1, None), (2, None), (3, 2), (4, 1)],
        )
        self.assertEqual(ordered[1]["attention"][0]["priority"], 0)
        self.assertIsNone(schedule([pull(2)], records, now=10)[0]["position"])
        self.assertEqual(
            schedule([pull(2), {"pr": 1, "merged": True}], records, now=10)[0][
                "position"
            ],
            1,
        )

    def test_overlap_delays_fresh_final_only(self):
        rows = [
            pull(paths=["auth"], draft=True),
            pull(
                2,
                paths=["auth"],
                openings={"audit": 1},
                policy={"final": {"audit": {"phase": "cold"}}},
                signoff=False,
            ),
        ]
        blocked = schedule(rows, [], now=1)[1]
        self.assertIn("#1", blocked["concerns"][0])
        self.assertNotIn("--cold", blocked["attention"][0]["next"])
        rows[1]["openings"]["regular"] = 1
        self.assertIn(
            "--kind regular", schedule(rows, [], now=1)[1]["attention"][0]["next"]
        )
        del rows[1]["openings"]["regular"]
        rows[1]["owner"] = "delivery"
        rows[1]["assignments"] = {}
        rows[1]["candidates"] = [
            {
                "agent": "returning",
                "kinds": ["audit"],
                "qualified": True,
                "availability": "available",
            }
        ]
        final = schedule(rows[1:], [], now=1)[0]["attention"][0]
        self.assertIn("--kind audit --cold", final["next"])
        self.assertEqual(final["recipient"], "delivery")

    def test_review_qualified_shared_coverage_and_remaining_count(self):
        row = pull(
            openings={"auth": 2, "gateway": 1},
            signoff=False,
            history=[{"agent": "z", "action": "verdict", "coverage": "declared"}],
            candidates=[
                {
                    "agent": a,
                    "kinds": ["auth", "gateway"],
                    "qualified": True,
                    "availability": "available",
                }
                for a in ("a", "z", "b")
            ],
            availability={"a": "busy"},
            approved={"auth": ["b"]},
        )
        result = schedule([row], [], now=10)[0]["attention"]
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["recipient"], "z")
        self.assertIn("Resume z", result[0]["next"])
        self.assertIn("--kind auth --kind gateway", result[0]["next"])
        self.assertIsNone(result[1]["recipient"])
        self.assertNotIn("gateway", result[1]["next"])

    def test_freeze_review_never_resumes_and_scopes_compose(self):
        records = [
            decision("group", pr=1, issues=[10], lane="api"),
            decision("hold", issues=[10], until=40),
            decision("pause", lane="api", until=50),
            decision("resume", issues=[10]),
        ]
        first, other = schedule([pull(), pull(2)], records, now=55)
        self.assertTrue(first["held"])
        self.assertIsNone(first["position"])
        self.assertEqual(first["attention"][0]["priority"], 0)
        self.assertEqual(other["position"], 1)
        records.append(decision("resume", lane="api"))
        self.assertEqual(schedule([pull()], records, now=60)[0]["position"], 1)

    def test_park_until_either_trigger_without_resetting_age(self):
        records = [decision("defer", pr=1, depends=[2], until=4 * STALL)]
        row = pull(updated=STALL)
        parked = schedule([row], records, now=2 * STALL)[0]
        self.assertEqual(parked["next_at"], 4 * STALL)
        self.assertEqual([a["priority"] for a in parked["attention"]], [2])
        for rows, now in (
            ([row], 4 * STALL),
            ([row, {"pr": 2, "merged": True}], 2 * STALL),
        ):
            resumed = schedule(rows, records, now=now)[0]
            self.assertFalse(resumed["deferred"])
            self.assertEqual(resumed["age"], now)
            self.assertEqual(resumed["attention"][0]["priority"], 0)
        self.assertNotIn("attention", row)

    def test_assignment_extension_and_loss(self):
        records = [decision("assign", pr=1, role="reviewer", owner="reader", until=20)]
        row = pull(
            owner="boss",
            availability={"reader": "active"},
            active=[("reader", "regular")],
            openings={"regular": 1},
            signoff=False,
        )
        self.assertIn(
            "extended once",
            schedule([row], records, now=20)[0]["attention"][0]["summary"],
        )
        self.assertEqual(
            schedule([row], records, now=20 + STALL)[0]["attention"][0]["priority"], 0
        )
        row["availability"]["reader"] = "ended"
        urgent = schedule([row], records, now=5)[0]["attention"][0]
        self.assertEqual(urgent["recipient"], "boss")
        self.assertIn("ended", urgent["summary"])
        del row["availability"]["reader"]
        self.assertIn(
            "unknown", schedule([row], records, now=20)[0]["attention"][0]["summary"]
        )
        row["progress_at"] = 19
        self.assertEqual(schedule([row], records, now=20)[0]["next_at"], 19 + STALL)

    def test_drain_and_stable_decisions(self):
        records = [decision("drain", until=15, review_at=50)]

        def at(now):
            return schedule([pull()], records, now=now)[0]

        self.assertEqual(at(1)["attention"], at(14)["attention"])
        self.assertEqual(at(14)["position"], 1)
        self.assertTrue(at(15)["held"])
        self.assertEqual(at(15)["next_at"], 50)

    def test_specialist_capacity_goes_to_oldest_then_released(self):
        reader = {
            "agent": "specialist",
            "kinds": ["auth"],
            "qualified": True,
            "availability": "available",
        }
        rows = [
            pull(
                i, ready_at=i, signoff=False, openings={"auth": 1}, candidates=[reader]
            )
            for i in (2, 1)
        ]
        first, second = schedule(rows, [], now=100)
        self.assertEqual(first["pr"], 1)
        self.assertEqual(first["attention"][0]["recipient"], "specialist")
        self.assertIsNone(second["attention"][0]["recipient"])
        self.assertIn("specialist busy", second["concerns"])
        rows[1]["merged"] = True
        remaining = schedule(rows, [], now=101)[0]
        self.assertEqual(remaining["attention"][0]["recipient"], "specialist")
        self.assertEqual(remaining["age"], 99)

    def test_handoff_keeps_stall_and_escalates(self):
        records = [
            decision("assign", pr=1, owner="one", until=3 * STALL),
            decision("handoff", pr=1, owner="two", until=4 * STALL),
            decision("assign", role="lead", owner="lead", until=4 * STALL),
            decision("assign", role="director", owner="director", until=4 * STALL),
        ]
        row = pull(tests="pending")
        stalled = schedule([row], records, now=STALL)[0]
        self.assertEqual(stalled["owner"], "two")
        self.assertEqual(stalled["attention"][0]["recipient"], "lead")
        self.assertEqual(stalled["next_at"], 2 * STALL)
        urgent = schedule([row], records, now=2 * STALL)[0]["attention"][0]
        self.assertEqual(urgent["recipient"], "director")
        self.assertNotEqual(urgent["id"], stalled["attention"][0]["id"])

    def test_only_explicit_not_required_qualifies_without_tests(self):
        rows = [
            pull(1, tests="missing"),
            pull(2, tests="skipped"),
            pull(3, tests="not-required"),
        ]
        missing, skipped, exempt = schedule(rows, [], now=1)
        self.assertEqual(missing["attention"][0]["next"], "aos pr tests 1")
        self.assertIsNone(missing["position"])
        self.assertIsNone(skipped["position"])
        self.assertEqual(exempt["position"], 1)

    def test_ruling_does_not_hide_other_decisions(self):
        record = decision(
            "ruling", topic="retire", default="no", owner="lead", until=10
        )
        pending = schedule([pull()], [record], now=1)[0]
        self.assertEqual(len(pending["attention"]), 2)
        self.assertEqual(pending["next_at"], 10)
        self.assertEqual(
            schedule([pull()], [record], now=10)[0]["rulings"], {"retire": "no"}
        )
        resolved = schedule([pull()], [record | {"decision": "yes"}], now=1)[0]
        self.assertEqual(resolved["rulings"], {"retire": "yes"})
        self.assertEqual(len(resolved["attention"]), 1)

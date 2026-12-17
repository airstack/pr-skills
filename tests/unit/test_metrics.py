import unittest

from aos.plugins.capture.metrics import profile


class Attribution(unittest.TestCase):
    def test_late_start_multiple_writes_and_missing_parent(self):
        change = {
            "schema": 1,
            "kind": "change",
            "source": "fleet",
            "id": "call",
            "bytes": 10,
        }
        start = {
            "schema": 1,
            "kind": "start",
            "parent": "missing",
            "id": "call",
            "route": "effects",
            "op": "post",
            "entry": "direct",
        }
        result = profile(
            [change, dict(change, bytes=15), dict(change, id="unknown"), start]
        )
        groups = result["fleet_writes_by_route"]
        child = groups["child/direct/effects/post"]
        self.assertEqual(
            (child["writes"], child["writing_calls"], child["bytes"]), (2, 1, 25)
        )
        self.assertEqual(groups["unattributed"]["bytes"], 10)
        self.assertEqual(child["equal_summaries"], 0)

    def test_coverage_joins_direct_and_nested_writers_without_guessing(self):
        start = {
            "schema": 1,
            "kind": "start",
            "entry": "launcher",
            "route": "review",
            "op": "plan",
            "id": "private-id",
            "harness": "claude",
        }
        child = dict(
            start,
            id="private-child",
            parent=start["id"],
            entry="direct",
            harness="codex",
        )
        write = {
            "schema": 1,
            "kind": "change",
            "source": "fleet",
            "id": child["id"],
            "bytes": 121,
        }
        end = {
            "schema": 1,
            "kind": "end",
            "id": start["id"],
            "duration_ns": 22,
            "exit": 1,
        }
        result = profile([write, end, child, start, start, dict(write, id="orphan")])
        groups = result["by_harness"]
        self.assertNotIn("private", str(groups))
        self.assertEqual(groups["claude"]["exits"], {"1": 1})
        self.assertEqual(
            groups["claude"]["routes"]["root/launcher/review/plan"]["duration_ns"][
                "p95"
            ],
            22,
        )
        self.assertEqual(groups["claude"]["fleet_writes_by_route"], {})
        key = "child/direct/review/plan"
        self.assertEqual(
            groups["codex"]["routes"][key],
            {"calls": 1, "unknown_exits": 1, "duration_ns": {"n": 0}},
        )
        self.assertEqual(groups["codex"]["fleet_writes_by_route"][key]["bytes"], 121)
        self.assertEqual(result["fleet_writes_by_route"]["unattributed"]["writes"], 1)

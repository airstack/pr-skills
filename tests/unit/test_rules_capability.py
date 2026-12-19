"""Exercise the actual gh error decoder, tracing and scoped capability cache."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.forge import Client, GitHub
from aos.plugins.scoped import rules
from tests.unit.test_observe_forge import _spans, _TraceContext

PLAN = "Upgrade to GitHub Pro or make this repository public to enable this feature."


class Rules(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / ".git").mkdir()
        self.message = PLAN
        self.repo = "R_1"
        self.enterContext(patch("aos.native.accounts.environment", return_value={}))
        self.enterContext(
            patch("aos.forge.transport.subprocess.run", side_effect=self.gh)
        )

    def gh(self, args, **kwargs):
        path = args[6].split("?")[0]
        if "/rules/branches/" in path and self.message:
            return subprocess.CompletedProcess(
                args,
                1,
                json.dumps({"message": self.message}).encode(),
                b"gh: rejected (HTTP 403)",
            )
        result = []
        if path == "repos/a/b":
            result = {
                "node_id": self.repo,
                "full_name": "a/b",
                "default_branch": "main",
            }
        elif "/branches/" in path and "/rules/" not in path:
            result = {"protection": {"enabled": False}}
        elif "check-runs" in path:
            result = {"check_runs": []}
        elif "actions/runs" in path:
            result = {"workflow_runs": []}
        return subprocess.CompletedProcess(args, 0, json.dumps(result).encode(), b"")

    def read(self, now):
        client = Client(self.root, "github.com", "a/b")
        with patch.object(rules, "time", return_value=now), _TraceContext() as call:
            result = rules.observe(GitHub(client), "a" * 40, "main")
        self.assertEqual(client.counts["user", "ci.branch"], 1)
        self.assertEqual(client.counts["user", "ci.check_runs"], 1)
        spans = [
            r
            for r in _spans(call)
            if r["operation"] == "forge.request"
            and r["attributes"].get("route") == "ci.rules"
        ]
        return result, spans

    def test_plan_only_and_expiry(self):
        result, spans = self.read(100)
        self.assertFalse(result.expected.known)
        self.assertEqual([g.reason for g in result.coverage.gaps], ["plan_unavailable"])
        self.assertEqual([s["status"] for s in spans], [1])
        self.assertEqual(spans[0]["attributes"]["reason"], "plan_unavailable")
        self.message = None
        cached, spans = self.read(999)
        self.assertEqual(spans, [])
        self.assertFalse(cached.expected.known)
        self.repo = "R_2"
        self.assertTrue(self.read(999)[0].expected.known)
        self.repo = "R_1"
        self.assertTrue(self.read(1000)[0].expected.known)

    def test_other_denials_remain_errors(self):
        self.message = "Resource not accessible by integration"
        for now in (100, 101):
            result, spans = self.read(now)
            self.assertFalse(result.expected.known)
            self.assertEqual(result.coverage.gaps[0].reason, "forbidden")
            self.assertEqual([s["status"] for s in spans], [2])

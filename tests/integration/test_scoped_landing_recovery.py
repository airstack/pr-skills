"""Regression checks for uncertain evidence and delayed issue closures."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from click.testing import CliRunner

from aos.forge.transport import Client, ForgeError
from tests.integration import test_scoped_workflow as flow


class LandingRecovery(TestCase):
    def setUp(self):
        self.flow = flow.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.create()
        self.call = self.flow.call
        self.call("ready", "203")
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")

    def test_partial_is_visible_without_override(self):
        self.flow.api.complete = False
        self.flow.checks["state"] = "unknown"
        result = self.call("merge", "203")
        self.assertEqual(result["merged"], "merged")
        self.assertEqual(result["review_coverage"], "partial")
        self.assertEqual(result["test_state"], "unknown")
        self.assertIn("Review coverage partial", str(result["warnings"]))
        self.assertIn("Test evidence unknown", str(result["warnings"]))

    def test_merge_shows_observed_tests_and_plan_gap(self):
        detail = "hosted lint passed · test-broker unit passed · Required checks unavailable on current GitHub plan"
        observed = {"hosted": {"lint": "passed"}, "test-broker": {"unit": "passed"}}
        self.flow.checks.update(
            state="unknown",
            detail=detail,
            observed_tests=observed,
            required_checks_known=False,
        )
        status = self.call("status", "203")
        self.assertEqual(status["observed_tests"], observed)
        self.assertIs(status["required_checks_known"], False)
        result = CliRunner().invoke(self.flow.cmd, ["pr", "merge", "203"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(detail, result.output)
        self.assertIn("test_state: unknown", result.output)
        self.assertIn("GitHub required checks unknown", result.output)
        self.assertNotIn("A pass cannot be confirmed", result.output)

    def test_passing_merge_preserves_observations(self):
        observed = {"hosted": {"unit": "passed"}}
        self.flow.checks.update(
            detail="hosted unit passed",
            observed_tests=observed,
            required_checks_known=True,
        )
        result = self.call("merge", "203")
        self.assertEqual(result["tests"], "hosted unit passed")
        self.assertEqual(result["observed_tests"], observed)
        self.assertTrue(result["required_checks_known"])

    def test_missing_visible_in_text(self):
        self.flow.checks["state"] = "missing"
        result = CliRunner().invoke(self.flow.cmd, ["pr", "merge", "203"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Test evidence missing", result.output)

    @patch("aos.plugins.scoped.workflow.sleep")
    def test_lagging_close(self, sleep):
        api = self.flow.api
        original = api.issue

        def read(n):
            if n == 1 and api.pr.merged_at and not sleep.called:
                return flow.issue(n)
            return original(n)

        api.issue = read
        result = self.call("merge", "203")
        sleep.assert_called_once()
        self.assertFalse(result["followups"])
        self.assertEqual(result["issue_states"]["1"], "closed")
        self.assertNotIn("Owner follow-up", str(result["warnings"]))

    def test_short_head(self):
        result = CliRunner().invoke(
            self.flow.cmd, ["pr", "merge", "203", "--head", flow.PR.head[:12]]
        )
        self.assertIn("full 40-character head", result.output)
        self.assertIn(flow.PR.head, result.output)
        self.assertFalse(self.flow.api.merges)


class TransientRead(TestCase):
    @patch("aos.forge.transport.sleep")
    @patch("aos.native.accounts.environment", return_value={})
    @patch("aos.forge.transport.subprocess.run")
    def test_read_only_once(self, run, env, sleep):
        client = Client(Path("."), "github.com", "a/b")
        failed = Mock(returncode=1, stderr=b"gh: unavailable (HTTP 503)")
        run.side_effect = [
            failed,
            Mock(returncode=0, stdout=b"[]"),
            failed,
            failed,
            failed,
        ]
        self.assertTrue(client.pages("checks", "checks").complete)
        self.assertEqual(client.counts["user", "checks"], 2)
        self.assertFalse(client.pages("checks", "checks").complete)
        self.assertEqual(client.counts["user", "checks"], 4)
        with self.assertRaises(ForgeError):
            client.request("write", "issues", method="POST", data={})
        self.assertEqual(client.counts["write", "write"], 1)

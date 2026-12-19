"""Offline evidence matrix. Provider reads require only pull and comment access."""

import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from click.testing import CliRunner

from aos.forge import Client, GitHub, ci
from aos.forge.facts import Comment
from aos.forge.transport import Collection, ForgeError
from aos.plugins.scoped import evidence
from aos.plugins.scoped.runtime import compose
from aos.plugins.scoped.test_provider import tags

HEAD = "a" * 40
BASE = "b" * 40
TREE = "c" * 40
PR = SimpleNamespace(
    number=203,
    repository=SimpleNamespace(name="org/app"),
    head=HEAD,
    base=BASE,
    target="main",
)
RUN = {
    "head": HEAD,
    "suite": "unit",
    "run": "123",
    "attempt": 1,
    "result": "passed",
    "started": "2026-01-01T12:00:00Z",
    "passed": 42,
}


def report(author="ann", **overrides):
    data = {"provider": "runner", "repo": "org/app", "pr": 203, **RUN, **overrides}
    body = (
        "<!-- @aos action=test "
        + " ".join(f"{k}={v}" for k, v in data.items())
        + " v=2 -->"
    )
    return Comment(1, author, "link", body, "edit time")


def read(*comments, **kwargs):
    return evidence.summary(None, PR, comments, source="runner", **kwargs)


class Reports(unittest.TestCase):
    def test_attempts(self):
        now = "2026-01-02T00:00:00Z"
        pending = report(attempt=2, result="pending")
        for extra, state in [
            ([pending], "pending"),
            ([pending, report(attempt=2, result="failed")], "failed"),
            ([report(run="other", started=now, result="timed_out")], "failed"),
            ([report(run="other", started=now, result="neutral")], "skipped"),
            ([report(run="other", started=now, result="cancelled")], "unknown"),
            ([report(run="other")], "unknown"),
            ([report(result="failed")], "unknown"),
            ([report(started="invalid")], "unknown"),
            ([report(attempt=-1)], "unknown"),
            ([report(provider="elsewhere", result="failed")], "passed"),
        ]:
            with self.subTest(extra=extra):
                self.assertEqual(read(*extra, report())["state"], state)
        self.assertIn("age_seconds", read(pending)["suites"][0]["rows"][0])

    def test_scope(self):
        for record, query in [
            (report(repo="bad/app"), {}),
            (report(pr=204), {}),
            (report(head=TREE), {}),
            (report(head=TREE), {"head": TREE}),
            (report(base=TREE, candidate=TREE), {"candidate": TREE}),
            (report(suite="integration"), {}),
            (report(candidate=BASE), {"candidate": TREE}),
            (report(environment="mac"), {"environment": "linux"}),
            (report(), {"inputs": "new"}),
            (report(), {"suite": "integration"}),
            (replace(report(), body="example\n" + report().body), {}),
        ]:
            with self.subTest(record=record):
                self.assertEqual(read(record, **query)["state"], "missing")
        integration = report(suite="integration", candidate=TREE, base=BASE)
        self.assertEqual(read(integration, candidate=TREE)["state"], "passed")
        self.assertEqual(read(integration, report())["state"], "missing")
        self.assertEqual(read(integration, report(), suite="unit")["state"], "passed")

    def test_ci_reader(self):
        api = Mock(spec=["pull", "comments"])
        api.pull.return_value = PR
        api.comments.return_value = Collection(
            (report(), report(), report("bob")), True
        )
        with patch.object(evidence, "forge", return_value=api):
            cmd = compose(Path("/consumer"), evidence.ACTIONS, loader=lambda *_: None)
            result = CliRunner().invoke(
                cmd,
                [
                    "pr",
                    "tests",
                    "203",
                    "--source",
                    "runner",
                    "--suite",
                    "unit",
                    "--head",
                    HEAD,
                    "--json",
                ],
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, 0, result.output)
        data = json.loads(result.stdout)["data"]
        self.assertEqual(data["version"], 2)
        self.assertIsNone(data["required_checks_known"])
        self.assertEqual(data["observed_tests"], {"runner": {"unit": "passed"}})
        rows = data["suites"][0]["rows"]
        self.assertEqual([r["author"] for r in rows], ["ann", "bob"])
        self.assertEqual(
            (rows[0]["passed"], rows[0]["updated"], rows[0]["url"]),
            (42, "edit time", "link"),
        )
        api.pull.assert_called_once_with(203)

    def test_provider_query_reads_later_pages_without_hosted_access(self):
        def item(number, body):
            return {
                "id": number,
                "user": {"login": "builder"},
                "body": body,
                "updated_at": "now",
                "html_url": f"url/{number}",
            }

        def transport(method, path, data, headers):
            self.assertEqual(method, "GET")
            prefix = "repos/org/app/issues/203/comments?per_page=100&page="
            if path == prefix + "1":
                return [
                    item(1, report().body),
                    *(item(i, "quoted") for i in range(2, 101)),
                ]
            self.assertEqual(path, prefix + "2")
            return [
                item(101, report(attempt=2, result="failed").body),
                item(102, report().body),
            ]

        api = GitHub(
            Client(Path("/consumer"), "github.com", "org/app", transport=transport)
        )
        with (
            patch.object(api, "pull", return_value=PR),
            patch.object(evidence, "forge", return_value=api),
        ):
            cmd = compose(Path("/consumer"), evidence.ACTIONS, loader=lambda *_: None)
            result = CliRunner().invoke(
                cmd,
                ["pr", "tests", "203", "--source", "runner", "--json"],
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, 0, result.output)
        data = json.loads(result.stdout)["data"]
        self.assertEqual(data["state"], "failed")
        self.assertEqual(len(data["suites"][0]["rows"]), 2)

    def test_plan_gap_keeps_suite_results_and_other_errors(self):
        check = ci.Check(
            "check_run",
            "check_run:1",
            "lint",
            "passed",
            "completed",
            "success",
            HEAD,
            None,
        )
        plan = ci.Gap("required", "plan_unavailable")
        forbidden = ci.Gap("required", "forbidden")

        def combined(*gaps, result="passed"):
            obs = ci.Observation(
                HEAD, "main", (check,), (), ci.Expected(False), ci.Coverage(False, gaps)
            )
            with patch.object(ci, "observe", return_value=obs):
                return evidence.summary(
                    Mock(), PR, (report(provider="test-broker", result=result),)
                )

        data = combined(plan)
        self.assertEqual(data["state"], "unknown")
        self.assertEqual(
            data["gaps"], ["Required checks unavailable on current GitHub plan"]
        )
        self.assertIn("test-broker unit passed", data["detail"])
        self.assertIn("hosted lint passed", data["detail"])
        self.assertFalse(data["required_checks_known"])
        self.assertEqual(
            data["observed_tests"],
            {"hosted": {"lint": "passed"}, "test-broker": {"unit": "passed"}},
        )
        for result in ("failed", "pending"):
            self.assertEqual(combined(plan, result=result)["state"], result)
        self.assertIn("required forbidden", combined(plan, forbidden)["gaps"])
        self.assertEqual(
            combined(forbidden)["gaps"],
            ["Required checks unknown", "required forbidden"],
        )
        self.assertEqual(
            combined(plan, ci.Gap("statuses", "partial"))["suites"][0]["state"],
            "unknown",
        )

    def test_same_suite_preserves_each_source_without_promoting_stale_rows(self):
        check = ci.Check(
            "check_run",
            "check_run:1",
            "unit",
            "failed",
            "completed",
            "failure",
            HEAD,
            None,
        )
        obs = ci.Observation(
            HEAD,
            "main",
            (check,),
            (),
            ci.Expected(False),
            ci.Coverage(False, (ci.Gap("required", "plan_unavailable"),)),
        )
        with patch.object(ci, "observe", return_value=obs) as observe:
            data = evidence.summary(
                Mock(), PR, (report(provider="test-broker"), report(head=TREE))
            )
        observe.assert_called_once()
        self.assertEqual(
            data["observed_tests"],
            {"hosted": {"unit": "failed"}, "test-broker": {"unit": "passed"}},
        )
        self.assertEqual(data["state"], "failed")
        self.assertIn("hosted unit failed · test-broker unit passed", data["detail"])

    def test_hosted(self):
        check = ci.Check(
            "check_run",
            "check_run:1",
            "unit",
            "pending",
            "in_progress",
            None,
            HEAD,
            None,
            run_id=2,
            attempt=1,
            job_id=3,
            required=True,
        )
        other = replace(check, id="check_run:2", job_id=4, state="failed")
        required = ci.Requirement("unit", None, "ruleset")

        def combined(*checks, expected=None, complete=True):
            obs = ci.Observation(
                HEAD,
                "main",
                checks,
                (),
                expected or ci.Expected(True),
                ci.Coverage(True),
            )
            with patch.object(ci, "observe", return_value=obs):
                return evidence.summary(Mock(), PR, (report(),), complete=complete)

        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(combined(check)["state"], "pending")
            self.assertEqual(combined(check, other, complete=False)["state"], "failed")
            self.assertEqual(combined(expected=ci.Expected(False))["state"], "unknown")
            self.assertEqual(
                combined(expected=ci.Expected(True, (required,)))["state"], "missing"
            )
            data = combined(expected=ci.Expected(True, (required,)))
            self.assertTrue(data["required_checks_known"])
            self.assertEqual(data["observed_tests"], {"runner": {"unit": "passed"}})
            self.assertIn("required unit missing", data["detail"])
            self.assertEqual(combined(complete=False)["state"], "unknown")
            os.environ.update(
                GITHUB_RUN_ID="2", GITHUB_RUN_ATTEMPT="1", GITHUB_JOB="unit"
            )
            self.assertEqual(combined(check)["state"], "pending")
            os.environ["GITHUB_JOB_ID"] = "3"
            self.assertEqual(combined(check)["state"], "passed")
            data = combined(check, other)
            self.assertTrue(data["caller"]["required"])
            self.assertEqual(data["state"], "failed")
        with patch.object(ci, "observe", side_effect=ForgeError("offline")):
            data = evidence.summary(Mock(), PR, (report(),))
            self.assertEqual(data["state"], "unknown")
            self.assertEqual(data["suites"][0]["rows"][0]["result"], "passed")
            self.assertEqual(data["observed_tests"], {"runner": {"unit": "passed"}})
            self.assertIn(
                "runner unit passed · Hosted checks unavailable", data["detail"]
            )


class Publication(unittest.TestCase):
    def setUp(self):
        self.comments = [report("bob")]
        self.api = Mock()
        self.api.client.root = Path("/consumer")
        self.api.viewer.return_value = "ann"
        self.api.comments.side_effect = lambda n: Collection(tuple(self.comments), True)
        self.api.comment.side_effect = lambda pr, body, marker: self.comments.append(
            Comment(2, "ann", "mine", body, "now")
        )
        self.api.edit_comment.side_effect = self.edit

    def edit(self, previous, body):
        self.assertEqual(previous, self.comments[-1])
        self.comments[-1] = replace(previous, body=body)

    def publish(self, *records):
        return evidence.publish(self.api, PR, "runner", records)["state"]

    def test_quiet_updates(self):
        second = dict(RUN, suite="custom --> @ping", logs="private", result="pending")
        self.assertEqual(self.publish(RUN, second), "observed")
        self.assertEqual(self.publish(RUN, second), "unchanged")
        self.api.edit_comment.assert_not_called()
        self.assertEqual(self.publish(dict(second, result="failed")), "observed")
        self.api.edit_comment.assert_called_once()
        self.assertEqual(self.comments[0], report("bob"))
        body = self.comments[1].body
        self.assertNotIn("private", body)
        self.assertNotIn("@ping", body)
        self.assertEqual(
            [r["result"] for r, valid in tags(body) if valid], ["passed", "failed"]
        )

    def test_race(self):
        self.publish(RUN)

        def compete(previous, body):
            self.api.edit_comment.side_effect = self.edit
            self.edit(previous, report(suite="extra").body)

        self.api.edit_comment.side_effect = compete
        self.assertEqual(self.publish(dict(RUN, suite="next")), "observed")
        self.assertEqual(
            {r["suite"] for r, _ in tags(self.comments[-1].body)},
            {"unit", "extra", "next"},
        )
        self.api.edit_comment.side_effect = None
        self.assertEqual(self.publish(dict(RUN, suite="lost")), "unknown")

    def test_lost_reply_and_attribution(self):
        def lost(pr, body, marker):
            self.comments.append(Comment(2, "ann", "mine", body, "now"))
            raise ForgeError("reply lost", uncertain=True)

        self.api.comment.side_effect = lost
        data = dict(RUN, agent="builder", skill="pr-implementer")
        self.assertEqual(self.publish(data), "observed")
        self.assertEqual(self.publish(data), "unchanged")
        self.api.comment.assert_called_once()
        self.api.edit_comment.assert_not_called()
        self.assertIn("agent=builder", self.comments[-1].body)

    def test_footer_counts_toward_report_limit(self):
        from aos.plugins.scoped.test_provider import _fit

        current = dict(RUN, provider="runner")
        older = dict(current, attempt=2)
        size = len(_fit([current], [older], False)[0])
        footer = "a" * (65536 - size)
        body, rows = _fit([current], [older], False, footer)
        self.assertLessEqual(len(body), 65536)
        self.assertEqual(rows, [current])
        self.assertTrue(body.endswith(footer + "\nOlder test history omitted."))

    def test_signed_report_preserves_publisher_until_results_change(self):
        with (
            patch(
                "aos.plugins.scoped.test_provider.trusted",
                return_value={"signatures": {"footer": "From {AGENT_ID}"}},
            ),
            patch.dict(os.environ, AOS_PUBLIC_AGENT="author"),
        ):
            self.assertEqual(self.publish(RUN), "observed")
            os.environ["AOS_PUBLIC_AGENT"] = "reader"
            self.assertEqual(self.publish(RUN), "unchanged")
            self.api.edit_comment.assert_not_called()
            self.assertTrue(self.comments[-1].body.endswith("From author"))
            self.assertEqual(self.publish(dict(RUN, suite="other")), "observed")
            body = self.comments[-1].body
            self.assertEqual(body.count("From "), 1)
            self.assertTrue(body.endswith("From reader"))
            self.assertEqual(len(list(tags(body))), 2)

    @patch(
        "aos.plugins.scoped.test_provider.trusted",
        return_value={"signatures": {"footer": "Signed"}},
    )
    def test_trim_history(self, trusted):
        rows = [dict(RUN, attempt=i) for i in range(1, 15)]
        self.assertEqual(self.publish(*rows), "observed")
        self.assertEqual(self.publish(rows[-1]), "unchanged")
        body = self.comments[-1].body
        self.assertTrue(body.endswith("Signed\nOlder test history omitted."))
        self.assertEqual([r["attempt"] for r, _ in tags(body)], list(range(14, 5, -1)))

"""Run the ordinary five-call flow with an offline destination."""

import json
import sqlite3
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, current_thread
from unittest.mock import patch

from click.testing import CliRunner

from aos.forge import Collection, ForgeError
from aos.forge.facts import Outcome
from aos.plugins.scoped import commands, workflow
from tests.unit.test_scoped_issues import PR, REPO, issue
from tests.unit.test_scoped_reviews import Forge


class Destination(Forge):
    def __init__(self, root):
        super().__init__()
        self.pr = None
        self.repository = REPO
        self.client = type(
            "Client", (), {"root": root, "host": REPO.host, "repo": REPO.name}
        )()
        self.merges = []

    def pulls(self):
        return Collection((self.pr,) if self.pr else (), True)

    def create_pull(self, title, body, **kwargs):
        self.pr = replace(PR, title=title, body=body, author="shared", **kwargs)
        return Outcome("observed", "inspect", self.pr.url)

    def closing_links(self, pr):
        return Collection((), True)

    def paths(self, pr):
        return Collection(("lib.py",), True)

    def issue(self, n):
        return replace(
            issue(n), state="closed" if self.pr.merged_at and n in (1, 2) else "open"
        )

    def ready(self, pr):
        self.pr = replace(pr, draft=False)
        return Outcome("observed", "inspect", pr.url)

    def merge(self, pr, method):
        self.merges.append(pr.head)
        self.pr = replace(pr, state="closed", merged_at="now", merge_commit="merged")
        return Outcome("observed", "inspect", "merged")

    landing_note = Forge.comment


class Workflow(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        self.api = Destination(root)
        self.cmd = commands.cli(root)
        for module in ("workflow", "reviews", "issues"):
            self.enterContext(
                patch(f"aos.plugins.scoped.{module}.forge", return_value=self.api)
            )
        self.enterContext(
            patch(
                "aos.plugins.scoped.issues._git",
                side_effect=["work", PR.head, "Change"],
            )
        )
        self.enterContext(patch("aos.plugins.scoped.issues._publish"))
        self.enterContext(patch("aos.plugins.scoped.policy.trusted", return_value={}))
        self.enterContext(patch("aos.plugins.scoped.reviews.trusted", return_value={}))
        self.checks = {"state": "passed", "detail": "unit passed"}
        for name in ("reviews", "evidence"):
            self.enterContext(
                patch(f"aos.plugins.scoped.{name}.summary", return_value=self.checks)
            )

    def call(self, *args):
        result = CliRunner().invoke(
            self.cmd, ["pr", *args, "--json"], catch_exceptions=False
        )
        self.assertEqual(result.exit_code, 0, result.output)
        return json.loads(result.stdout)["data"]

    def create(self):
        result = self.call("create", "--closes", "1", "2", "--refs", "3")
        self.assertEqual(result["closes"], [1, 2])
        self.assertEqual(result["refs"], [3])

    def test_create_ready_runs_both_operations_and_publishes_once(self):
        with patch.object(self.api, "ready", wraps=self.api.ready) as ready:
            result = self.call("create", "--ready", "--closes", "1")
        self.assertEqual(result["openings"], {"regular": 1})
        self.assertEqual(result["head"], PR.head)
        self.assertEqual(result["closes"], [1])
        self.assertFalse(self.api.pr.draft)
        ready.assert_called_once()
        with sqlite3.connect(self.api.client.root / ".git/aos/events.sqlite") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM traces").fetchone()[0], 1)
            self.assertEqual(
                db.execute(
                    "SELECT value FROM spans JOIN strings ON operation_id=strings.id WHERE value IN ('pr.create','pr.ready') ORDER BY spans.id"
                ).fetchall(),
                [("pr.create",), ("pr.ready",)],
            )
        db.close()

    def test_create_ready_reuses_draft_and_dispatches_ready_hooks(self):
        from types import SimpleNamespace

        from aos.core.extensions import Selection
        from aos.plugins.scoped.runtime import compose

        self.create()
        called = []

        def record(frame, result):
            called.append(
                (frame.command, frame.args.head, frame.args.target, result["ok"])
            )

        hook = SimpleNamespace(
            phase="after",
            write=False,
            dry_run=False,
            env=(),
            provider="demo",
            load=lambda: record,
        )

        def warn(frame):
            called.append("before")
            frame.refuse("advisory")

        advisory = SimpleNamespace(**vars(hook))
        advisory.phase = "before"
        advisory.load = lambda: warn
        self.cmd = compose(
            self.api.client.root,
            commands.actions(),
            loader=lambda *_: Selection("digest", {}, {"pr.ready": [advisory, hook]}),
        )
        with patch("aos.plugins.scoped.issues._git", side_effect=["work", PR.head]):
            result = self.call("create", "--ready", "--closes", "1", "2", "--refs", "3")
        self.assertTrue(result["reused"])
        self.assertEqual(called, ["before", ("pr.ready", PR.head, PR.target, True)])

    def test_ready_changed_during_publication_keeps_link_warnings_on_reuse(self):
        self.call("create", "--refs", "1")

        def race(pr):
            self.api.pr = replace(pr, draft=False, head="f" * 40)
            return Outcome("observed", "inspect", pr.url)

        with (
            patch.object(self.api, "ready", side_effect=race),
            patch("aos.plugins.scoped.issues._git", side_effect=["work", PR.head]),
        ):
            result = CliRunner().invoke(
                self.cmd,
                ["pr", "create", "--ready", "--refs", "1", "--closes", "1"],
                catch_exceptions=False,
            )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("changed during publication", result.output)
        self.assertIn("#1 requested twice", result.output)
        self.assertIn("aos pr status 203", result.output)

    def test_create_ready_rejects_newer_push_before_publication(self):
        with (
            patch.object(
                self.api,
                "pull",
                side_effect=lambda n: replace(self.api.pr, head="f" * 40),
            ),
            patch.object(self.api, "ready") as ready,
        ):
            result = CliRunner().invoke(
                self.cmd,
                ["pr", "create", "--ready", "--closes", "1"],
                catch_exceptions=False,
            )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("PR exists at url", result.output)
        self.assertIn("aos pr status 203", result.output)
        ready.assert_not_called()
        self.assertTrue(self.api.pr.draft)

    def test_live_review_trace_context(self):
        self.create()
        self.call("ready", "203")
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        with sqlite3.connect(self.api.client.root / ".git/aos/events.sqlite") as db:
            rows = db.execute("""SELECT op.value, agent.value, role.value FROM traces t
                JOIN contexts c ON c.id=t.context_id JOIN strings op ON op.id=t.operation_id
                JOIN strings agent ON agent.id=c.participant_id JOIN strings role ON role.id=c.role_id
                WHERE op.value IN ('pr.review','pr.approve') ORDER BY t.id""").fetchall()
            issues = db.execute(
                "SELECT DISTINCT number FROM trace_work WHERE work_type=2 AND relationship=2 ORDER BY number"
            ).fetchall()
        db.close()
        self.assertEqual(
            rows, [(op, "reader", "pr-reviewer") for op in ("pr.review", "pr.approve")]
        )
        self.assertEqual(issues, [(1,), (2,), (3,)])

    def test_review_includes_issue_context_without_duplicate_reads(self):
        self.create()
        with patch.object(
            self.api,
            "issue",
            side_effect=lambda n: (
                replace(issue(n), body="x" * 1100) if n == 3 else issue(n)
            ),
        ) as lookup:
            result = self.call("review", "203", "--agent", "reader")
        self.assertEqual(lookup.call_count, 3)
        first, second, ref = result["issues"]
        self.assertEqual(first["body"], "Requirements")
        self.assertEqual(second["intent"], "closes")
        self.assertEqual(ref["intent"], "refs")
        self.assertEqual(ref["inspect"], "aos issue view 3")
        self.assertEqual(len(ref["body"]), 1000)

    def test_brief_overlaps_reads_and_joins_before_policy(self):
        self.create()
        started = Barrier(2, timeout=5)
        workers = []
        original = self.api.reviews
        summarize = workflow.review_summary

        def native(number):
            workers.append(current_thread())
            started.wait()
            return original(number)

        def validation(*args, **kwargs):
            started.wait()
            return self.checks

        def policy(*args, **kwargs):
            self.assertFalse(any(t.is_alive() for t in workers))
            return summarize(*args, **kwargs)

        with (
            patch.object(self.api, "reviews", side_effect=native),
            patch.object(self.api, "issue", wraps=self.api.issue) as issues,
            patch.object(workflow, "review_summary", side_effect=policy),
            patch.object(
                workflow.evidence,
                "summary",
                side_effect=validation,
            ),
        ):
            self.call("ready", "203")
            self.assertEqual(issues.call_count, 3)
            self.call("merge", "203", "--override", "fixture")
            # One snapshot per brief, then fresh issue states after merge.
            self.assertEqual(issues.call_count, 9)

    def test_signed_ready_and_exception_keep_markers_and_private_reason(self):
        self.create()
        with patch.object(
            workflow, "trusted", return_value={"signatures": {"footer": "From owner"}}
        ):
            self.call("ready", "203")
            self.call("ready", "203")
            self.call("merge", "203", "--override", "private explanation")
        self.assertEqual(len(self.api.posts), 2)
        for post, action in zip(self.api.posts, ("ready", "exception"), strict=True):
            self.assertTrue(post.body.startswith(f"<!-- aos v2 action={action} "))
            self.assertTrue(post.body.endswith("\n\nFrom owner"))
            self.assertNotIn("private explanation", post.body)

    def test_ready_reuses_history_only_without_writes(self):
        self.create()
        with (
            patch.object(workflow, "trusted", return_value={}) as trusted,
            patch.object(self.api, "comments", wraps=self.api.comments) as comments,
            patch.object(workflow.broker, "backfill", return_value={"warnings": []}),
        ):
            self.call("ready", "203")
            self.assertEqual(comments.call_count, 2)
            self.call("ready", "203")
            self.assertEqual(comments.call_count, 3)
            trusted.return_value = {"testBroker": {"enabled": True}}
            self.call("ready", "203")
            self.assertEqual(comments.call_count, 5)

    def test_ready_surfaces_broker_recovery_without_replacing_review_step(self):
        self.create()
        with (
            patch.object(
                workflow, "trusted", return_value={"testBroker": {"enabled": True}}
            ),
            patch.object(
                workflow.broker,
                "backfill",
                return_value={
                    "warnings": [
                        "Publication unconfirmed: inspect with aos pr tests 203"
                    ],
                    "next": "aos test-broker publish 203",
                },
            ),
        ):
            result = self.call("ready", "203")
        self.assertFalse(self.api.pr.draft)
        self.assertIn("Test evidence: aos test-broker publish 203", result["warnings"])
        self.assertIn("review", result["next"].lower())

    def test_unavailable_issue_warns_in_policy_and_links(self):
        self.create()
        with patch.object(self.api, "issue", side_effect=ForgeError("offline")):
            result = self.call("ready", "203")
        self.assertEqual(result["issue_states"]["1"], "unknown")
        self.assertIn("Labels for #1 unavailable.", result["warnings"])
        self.assertIn("State of #1 unknown.", result["warnings"])

    def test_linked_security_label(self):
        self.create()
        self.api.issue = lambda n: replace(issue(n), labels=("security",))
        self.assertEqual(
            self.call("ready", "203")["openings"], {"regular": 1, "security": 1}
        )

    def test_draft_alone_prompts_before_submission(self):
        self.create()
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        result = self.call("merge", "203", "--head", PR.head)
        self.assertEqual(result["concerns"], ["draft"])
        self.assertFalse(result["submitted"])
        self.assertIn(PR.head, result["proceed"])
        self.assertTrue(self.api.pr.draft)
        self.assertFalse(self.api.merges)

    def test_board_advice_before_submitting_an_approved_pr(self):
        self.call("create", "--ready", "--closes", "1")
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        for flag, value, reason in (
            ("held", True, "Landing paused"),
            ("draining", True, "Draining"),
            ("deferred", True, "Landing deferred"),
            ("depends", [201], "Waiting for"),
        ):
            plan = {
                "rows": [{"pr": 203, flag: value}],
                "warnings": [],
                "complete": True,
            }
            with (
                self.subTest(flag=flag),
                patch.object(workflow.landing, "plan", return_value=plan),
            ):
                result = self.call("merge", "203", "--head", PR.head)
                self.assertFalse(result["submitted"])
                self.assertEqual(len(result["concerns"]), 1)
                self.assertIn(reason, result["concerns"][0])
                self.assertFalse(self.api.merges)
                if flag == "held":
                    self.assertEqual(result["next"], "aos board landing")
                    self.assertNotIn("proceed", result)
                else:
                    self.assertIn("--override", result["proceed"])
                    self.assertIn(PR.head, result["proceed"])
        self.call("merge", "203", "--head", PR.head)
        self.assertEqual(self.api.merges, [PR.head])

    def test_hold_skips_enqueue_but_allows_an_explicit_pinned_override(self):
        self.call("create", "--ready", "--closes", "1")
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        plan = {"rows": [{"pr": 203, "held": True}], "warnings": [], "complete": True}
        with (
            patch.object(workflow.landing, "plan", return_value=plan),
            patch.object(workflow.landing, "enqueue") as enqueue,
        ):
            queued = self.call("merge", "203", "--head", PR.head, "--queue")
            self.assertFalse(queued["submitted"])
            self.assertEqual(queued["next"], "aos board landing")
            enqueue.assert_not_called()
            self.assertFalse(self.api.merges)
            result = self.call(
                "merge", "203", "--head", PR.head, "--override", "Owner confirmed"
            )
        self.assertEqual(self.api.merges, [PR.head])
        self.assertIn("Landing paused", str(result["concerns"]))
        self.assertTrue(
            any(f"action=exception head={PR.head}" in p.body for p in self.api.posts)
        )

    def test_unreported_required_check_asks_before_merge(self):
        self.create()
        self.call("ready", "203")
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        self.checks.update(
            state="missing",
            suites=[
                {"suite": "build", "rows": [{"required": True, "state": "missing"}]}
            ],
        )
        result = self.call("merge", "203")
        self.assertIn("required checks missing: build", str(result))
        self.assertFalse(self.api.merges)

    def test_owner_receipts_keep_head_next_to_action_and_show_closures(self):
        def invoke(*args):
            result = CliRunner().invoke(self.cmd, ["pr", *args], catch_exceptions=False)
            self.assertEqual(result.exit_code, 0, result.stdout)
            self.assertIn(
                PR.head,
                result.stdout.splitlines()[:-1][-2 if args[0] != "merge" else -1],
            )
            self.assertRegex(
                result.stdout.splitlines()[-1], r"^\[aos:trace:[A-Za-z0-9_-]{8}\]$"
            )
            return result.stdout

        created = invoke("create", "--closes", "1")
        self.assertIn("closes: #1 (open)", created)
        self.assertIn("next: aos pr ready 203", created)
        ready = invoke("ready", "203")
        self.assertIn("regular=1", ready)
        self.assertIn("run merge alone", ready)
        self.assertIn("Closing link for #1 not observed", ready)
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        merged = invoke("merge", "203", "--head", PR.head)
        self.assertIn("closes: #1 (closed)", merged)
        self.assertIn("Merged: merged", merged)
        self.assertIn("read after merge", merged)
        self.assertNotIn("run merge alone", merged)

    def test_unknown_issue_state_keeps_warning_without_confirmation(self):
        from aos.core.output import render

        self.create()
        self.call("ready", "203")
        self.call("review", "203", "--agent", "reader")
        self.call("approve", "203", "--agent", "reader")
        original = self.api.issue

        def read(n):
            if self.api.pr.merged_at and n == 3:
                raise ForgeError("unavailable")
            return original(n)

        with patch.object(self.api, "issue", side_effect=read):
            result = self.call("merge", "203")
        receipt = render("pr.merge", result)
        self.assertIn("#3 (unknown)", receipt)
        self.assertIn("State of #3 unknown", receipt)
        self.assertNotIn("read after merge", receipt)

    def test_five_calls(self):
        self.create()
        self.assertEqual(self.call("ready", "203")["openings"], {"regular": 1})
        self.assertEqual(
            self.call("review", "203", "--agent", "reader")["head"], PR.head
        )
        self.assertTrue(self.call("approve", "203", "--agent", "reader")["signoff"])
        result = self.call("merge", "203")
        self.assertEqual(result["merged"], "merged")
        self.assertEqual(
            result["issue_states"], {"1": "closed", "2": "closed", "3": "open"}
        )
        self.assertEqual(self.api.merges, [PR.head])

    def strict(self, regular=1):
        self.enterContext(
            patch(
                "aos.plugins.scoped.policy.trusted",
                return_value={
                    "review": {"requireSignoff": True, "require": {"regular": regular}}
                },
            )
        )
        self.create()
        self.call("ready", "203")

    def test_parallel_regular_then_independent_cold(self):
        self.strict(2)
        self.api.pr = replace(self.api.pr, labels=("security",))
        for reader in ("one", "two"):
            self.call("review", "203", "--agent", reader)
        for reader in ("one", "one", "two"):
            result = self.call("approve", "203", "--agent", reader)
            self.assertFalse(result["signoff"])
            self.assertEqual(
                len(result["approved"]["regular"]), 2 if reader == "two" else 1
            )
        self.assertEqual(result["openings"], {"security": 1})
        self.assertFalse(self.call("merge", "203")["submitted"])
        for name in ("one", "fresh"):
            self.call("review", "203", "--agent", name, "--kind", "security", "--cold")
            verdict = self.call("approve", "203", "--agent", name, "--head", PR.head)
            self.assertEqual(verdict["signoff"], name == "fresh")
        self.assertEqual(verdict["approved"]["security"], ["fresh"])
        self.assertFalse(self.api.merges)
        self.assertEqual(
            self.call("merge", "203", "--head", PR.head)["merged"], "merged"
        )

    def test_strict_policy_uncertainty_does_not_hide_test_evidence(self):
        self.strict()
        with (
            patch.object(self.api, "paths", return_value=Collection((), False)),
            patch(
                "aos.plugins.scoped.reviews.summary", return_value=self.checks
            ) as summary,
        ):
            self.call("review", "203", "--agent", "peer")
            self.assertTrue(summary.call_args.kwargs["complete"])
            self.assertFalse(self.call("approve", "203", "--agent", "peer")["signoff"])

    def test_strict_incomplete_reviews_recover(self):
        self.strict()
        self.call("review", "203", "--agent", "peer")
        self.call("approve", "203", "--agent", "peer")
        for name in ("reviews", "comments", "paths"):
            with patch.object(self.api, name, return_value=Collection((), False)):
                deferred = self.call("merge", "203")
                self.assertFalse(deferred["submitted"])
                self.assertIn("incomplete review evidence", deferred["concerns"])
                self.assertIn(PR.head, deferred["proceed"])
                self.assertEqual(deferred["next"], "aos pr reviews 203")
                self.assertFalse(self.api.merges)
        self.checks.update(
            state="unknown", detail="Required checks unavailable on current GitHub plan"
        )
        self.assertEqual(self.call("merge", "203")["merged"], "merged")

    def test_strict_override_private_receipt_failure(self):
        self.strict()
        self.api.complete = False
        with patch.object(workflow.Cache, "save_receipt", return_value=False):
            result = self.call(
                "merge", "203", "--head", PR.head, "--override", "private detail"
            )
        self.assertEqual(result["merged"], "merged")
        self.assertIn("private override receipt", str(result["warnings"]))
        self.assertNotIn("private detail", str(self.api.posts))
        self.assertEqual(result["review_coverage"], "partial")

    def test_override_preserves_evidence_and_redacts_reason(self):
        self.create()
        self.call("ready", "203")
        self.checks["state"] = "failed"
        warning = self.call("merge", "203")
        self.assertIn(PR.head, warning["proceed"])
        self.assertFalse(self.api.merges)
        result = self.call("merge", "203", "--override", "private detail")
        self.assertIn("tests failed", result["concerns"])
        self.assertNotIn("private detail", str(self.api.posts))
        self.assertIn("action=exception", self.api.posts[-1].body)
        self.call("merge", "203")
        self.assertEqual(len(self.api.merges), 1)

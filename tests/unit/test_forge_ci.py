"""Hosted CI observation: normalization, attempts, required set and partial reads."""

import unittest
from threading import Barrier

from aos.forge import ci
from aos.forge.transport import Collection, ForgeError

HEAD = "a" * 40
OTHER = "b" * 40
ACTIONS = {"id": 15368, "slug": "github-actions"}


def check(
    ident,
    name,
    *,
    conclusion="success",
    status="completed",
    app=ACTIONS,
    run=None,
    head=HEAD,
):
    row = {
        "id": ident,
        "name": name,
        "head_sha": head,
        "status": status,
        "conclusion": conclusion if status == "completed" else None,
        "app": app,
        "html_url": f"https://github.test/c/{ident}",
        "started_at": "2026-12-18T10:00:00Z",
    }
    if run:
        row["details_url"] = f"https://github.test/o/r/actions/runs/{run}/job/{ident}"
    return row


def run_row(
    ident, attempt=1, *, head=HEAD, event="push", path=".github/workflows/ci.yml"
):
    return {
        "id": ident,
        "run_attempt": attempt,
        "workflow_id": 7,
        "path": path,
        "event": event,
        "head_sha": head,
        "head_branch": "topic",
        "status": "completed",
        "conclusion": "success",
        "html_url": f"https://github.test/runs/{ident}",
    }


class Fake:
    """Serve routes by operation. A ForgeError value is raised. A tuple (rows, False) is partial."""

    def __init__(self, **routes):
        self.routes = routes
        self.calls = []

    def _get(self, operation, path):
        self.calls.append((operation, path))
        value = self.routes.get(operation)
        if isinstance(value, dict) and path in value:
            value = value[path]
        if isinstance(value, ForgeError):
            raise value
        return value

    def pages(self, operation, path, key=None):
        value = self._get(operation, path)
        if value is None:
            value = ()
        complete = True
        if isinstance(value, tuple) and len(value) == 2 and value[1] is False:
            value, complete = value[0], False
        return Collection(tuple(value), complete)

    def request(self, operation, path, *, method="GET", data=None, headers=None):
        return self._get(operation, path)


def fake(**routes):
    routes.setdefault("ci.branch", {"protection": {"enabled": False}})
    return Fake(**routes)


def rule(*contexts):
    return {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": [{"context": c} for c in contexts]},
    }


class Normalize(unittest.TestCase):
    def test_conclusions_map_to_shared_states(self):
        rows = [
            check(1, "ok"),
            check(2, "bad", conclusion="failure"),
            check(3, "slow", conclusion="timed_out"),
            check(4, "gone", conclusion="cancelled"),
            check(5, "meh", conclusion="neutral"),
            check(6, "skip", conclusion="skipped"),
            check(7, "wait", status="in_progress"),
            check(8, "queued", status="queued"),
            check(9, "manual", conclusion="action_required"),
        ]
        got = {
            c.name: c
            for c in ci.observe(fake(**{"ci.check_runs": rows}), HEAD, "main").checks
        }
        self.assertEqual(
            {n: c.state for n, c in got.items()},
            {
                "ok": "passed",
                "bad": "failed",
                "slow": "failed",
                "gone": "unknown",
                "meh": "skipped",
                "skip": "skipped",
                "wait": "pending",
                "queued": "pending",
                "manual": "unknown",
            },
        )
        self.assertEqual(got["slow"].conclusion, "timed_out")
        self.assertEqual(got["ok"].url, "https://github.test/c/1")
        self.assertEqual((got["ok"].app, got["ok"].app_id), ("github-actions", 15368))

    def test_status_contexts_keep_the_latest_per_context(self):
        statuses = [
            {
                "id": 9,
                "context": "ext",
                "state": "success",
                "target_url": "https://x/9",
            },
            {"id": 4, "context": "ext", "state": "failure"},
            {"id": 5, "context": "other", "state": "pending"},
            {"id": 6, "context": "err", "state": "error"},
            {"id": 7, "context": "odd", "state": "mystery"},
        ]
        result = ci.observe(fake(**{"ci.statuses": statuses}), HEAD, "main")
        got = {c.name: c for c in result.checks}
        self.assertEqual(
            {n: c.state for n, c in got.items()},
            {"ext": "passed", "other": "pending", "err": "failed", "odd": "unknown"},
        )
        self.assertEqual(got["ext"].superseded, ("status:ext",))
        self.assertEqual(got["ext"].source, "status")
        self.assertTrue(result.coverage.complete)

    def test_rows_for_another_head_are_dropped_and_reported(self):
        rows = [check(1, "ok"), check(2, "stale", head=OTHER)]
        result = ci.observe(fake(**{"ci.check_runs": rows}), HEAD, "main")
        self.assertEqual([c.name for c in result.checks], ["ok"])
        self.assertIn(
            ci.Gap("check_runs", "head_mismatch", "check run 2"), result.coverage.gaps
        )
        self.assertFalse(result.coverage.complete)

    def test_malformed_rows_are_reported_not_trusted(self):
        result = ci.observe(
            fake(**{"ci.check_runs": [{"name": "x"}, check(1, "ok")]}), HEAD, "main"
        )
        self.assertEqual([c.name for c in result.checks], ["ok"])
        self.assertFalse(result.coverage.complete_for("check_runs"))

    def test_bad_input_is_refused(self):
        with self.assertRaises(ValueError):
            ci.observe(fake(), "main", "main")
        with self.assertRaises(ValueError):
            ci.observe(fake(), HEAD, "")


class Attempts(unittest.TestCase):
    def test_rerun_keeps_latest_attempt_and_counts_earlier_ones(self):
        rows = [
            check(10, "test", conclusion="failure", run=100),
            check(30, "test", conclusion="success", run=100),
            check(20, "lint", run=100),
        ]
        jobs = [
            {"id": 10, "run_id": 100, "run_attempt": 1},
            {"id": 20, "run_id": 100, "run_attempt": 1},
            {"id": 30, "run_id": 100, "run_attempt": 2},
        ]
        client = fake(
            **{
                "ci.check_runs": rows,
                "ci.workflow_runs": [run_row(100, attempt=2)],
                "ci.jobs": jobs,
            }
        )
        result = ci.observe(client, HEAD, "main")
        test = next(c for c in result.checks if c.name == "test")
        lint = next(c for c in result.checks if c.name == "lint")
        self.assertEqual(
            (test.id, test.state, test.attempt), ("check_run:30", "passed", 2)
        )
        self.assertEqual(test.superseded, ("check_run:10",))
        self.assertEqual((lint.attempt, lint.job_id, lint.run_id), (1, 20, 100))
        self.assertEqual(test.workflow_id, 7)
        self.assertTrue(result.coverage.complete)
        self.assertIs(result.find(run_id=100, attempt=2, job_id=30), test)
        self.assertIsNone(result.find(run_id=100))  # two jobs: ambiguous, no guess

    def test_single_attempt_runs_need_no_jobs_read(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "t", run=5)],
                "ci.workflow_runs": [run_row(5)],
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertEqual(result.checks[0].attempt, 1)
        self.assertNotIn("ci.jobs", [op for op, _ in client.calls])

    def test_rerun_that_fails_the_new_attempt_hides_the_old_pass(self):
        rows = [check(1, "t", run=5), check(2, "t", conclusion="failure", run=5)]
        client = fake(
            **{
                "ci.check_runs": rows,
                "ci.workflow_runs": [run_row(5, attempt=2)],
                "ci.jobs": [
                    {"id": 1, "run_id": 5, "run_attempt": 1},
                    {"id": 2, "run_id": 5, "run_attempt": 2},
                ],
            }
        )
        (only,) = ci.observe(client, HEAD, "main").checks
        self.assertEqual((only.state, only.attempt), ("failed", 2))

    def test_same_name_in_different_workflows_stays_separate(self):
        a, b = run_row(5), dict(run_row(6), workflow_id=8)
        rows = [check(1, "test", run=5), check(2, "test", conclusion="failure", run=6)]
        result = ci.observe(
            fake(**{"ci.check_runs": rows, "ci.workflow_runs": [a, b]}), HEAD, "main"
        )
        self.assertEqual(sorted(c.state for c in result.checks), ["failed", "passed"])

    def test_same_name_from_different_apps_stays_separate(self):
        rows = [
            check(1, "build", app={"id": 1, "slug": "a"}),
            check(2, "build", app={"id": 2, "slug": "b"}),
        ]
        result = ci.observe(fake(**{"ci.check_runs": rows}), HEAD, "main")
        self.assertEqual(len(result.checks), 2)

    def test_unknown_attempt_when_jobs_cannot_be_read(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "t", run=5)],
                "ci.workflow_runs": [run_row(5, attempt=2)],
                "ci.jobs": ForgeError("GitHub rejected request (403)"),
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertIsNone(result.checks[0].attempt)
        self.assertEqual(result.checks[0].state, "passed")
        self.assertIn(ci.Gap("attempts", "forbidden"), result.coverage.gaps)
        self.assertFalse(result.coverage.complete)

    def test_runs_pin_head_and_workflow(self):
        runs = [
            run_row(5, event="workflow_dispatch", path=".github/workflows/ci.yml"),
            run_row(6, event="workflow_dispatch", path=".github/workflows/other.yml"),
            run_row(7, head=OTHER, event="workflow_dispatch"),
            run_row(8, event="push"),
        ]
        result = ci.observe(fake(**{"ci.workflow_runs": runs}), HEAD, "main")
        self.assertEqual([r.id for r in result.runs], [5, 6, 8])
        self.assertEqual(
            [r.id for r in result.dispatched(".github/workflows/ci.yml")], [5]
        )
        self.assertIn(ci.Gap("runs", "head_mismatch", "run 7"), result.coverage.gaps)

    def test_check_from_a_run_we_could_not_read_is_flagged(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "t", run=5)],
                "ci.workflow_runs": ForgeError("GitHub rejected request (403)"),
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertIsNone(result.checks[0].attempt)
        self.assertFalse(result.coverage.complete_for("runs"))


class Required(unittest.TestCase):
    def test_ruleset_requirement_marks_checks_and_lists_missing(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "lint"), check(2, "docs")],
                "ci.rules": [rule("lint", "integration")],
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertTrue(result.expected.known)
        self.assertTrue(result.coverage.complete)
        self.assertEqual(
            {c.name: c.required for c in result.checks}, {"lint": True, "docs": False}
        )
        self.assertEqual([r.context for r in result.missing()], ["integration"])
        self.assertEqual(result.expected.requirements[0].source, "ruleset")

    def test_legacy_protection_checks_and_contexts(self):
        branch = {
            "protection": {
                "enabled": True,
                "required_status_checks": {
                    "enforcement_level": "everyone",
                    "contexts": ["lint", "ext"],
                    "checks": [{"context": "lint", "app_id": 15368}],
                },
            }
        }
        client = fake(
            **{
                "ci.branch": branch,
                "ci.check_runs": [check(1, "lint")],
                "ci.statuses": [{"id": 3, "context": "ext", "state": "success"}],
            }
        )
        result = ci.observe(client, HEAD, "main")
        reqs = {r.context: r for r in result.expected.requirements}
        self.assertEqual(set(reqs), {"lint", "ext"})
        self.assertEqual(reqs["lint"].app_id, 15368)
        self.assertIsNone(reqs["ext"].app_id)
        self.assertEqual(reqs["ext"].checks, ("status:ext",))
        self.assertEqual(result.missing(), ())
        self.assertTrue(all(c.required for c in result.checks))

    def test_required_app_must_match(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "build", app={"id": 9, "slug": "fake"})],
                "ci.rules": [
                    {
                        "type": "required_status_checks",
                        "parameters": {
                            "required_status_checks": [
                                {"context": "build", "integration_id": 15368}
                            ]
                        },
                    }
                ],
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertEqual([r.context for r in result.missing()], ["build"])
        self.assertFalse(result.checks[0].required)

    def test_no_requirements_is_known_empty(self):
        result = ci.observe(fake(**{"ci.check_runs": [check(1, "a")]}), HEAD, "main")
        self.assertEqual(
            (result.expected.known, result.expected.requirements), (True, ())
        )
        self.assertFalse(result.checks[0].required)

    def test_enforcement_off_requires_nothing(self):
        branch = {
            "protection": {
                "enabled": True,
                "required_status_checks": {
                    "enforcement_level": "off",
                    "contexts": ["a"],
                },
            }
        }
        result = ci.observe(fake(**{"ci.branch": branch}), HEAD, "main")
        self.assertEqual(
            (result.expected.known, result.expected.requirements), (True, ())
        )

    def test_unreadable_branch_leaves_required_unknown(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "lint")],
                "ci.branch": ForgeError("GitHub rejected request (404)"),
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertFalse(result.expected.known)
        self.assertIsNone(result.checks[0].required)
        self.assertIn(
            ci.Gap("required", "not_found", "branch protection"), result.coverage.gaps
        )
        self.assertTrue(result.coverage.complete_for("check_runs"))
        self.assertFalse(result.coverage.complete)

    def test_branch_without_protection_report_is_unknown(self):
        result = ci.observe(fake(**{"ci.branch": {"name": "main"}}), HEAD, "main")
        self.assertFalse(result.expected.known)

    def test_rules_read_failure_keeps_partial_requirements_unknown(self):
        branch = {
            "protection": {
                "enabled": True,
                "required_status_checks": {
                    "contexts": ["lint"],
                    "enforcement_level": "everyone",
                },
            }
        }
        client = fake(
            **{
                "ci.branch": branch,
                "ci.rules": ((rule("a"),), False),
                "ci.check_runs": [check(1, "lint"), check(2, "other")],
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertFalse(result.expected.known)
        self.assertEqual(
            {r.context for r in result.expected.requirements}, {"a", "lint"}
        )
        by_name = {c.name: c.required for c in result.checks}
        self.assertEqual(by_name, {"lint": True, "other": None})

    def test_workflow_rule_is_reported_unsupported(self):
        client = fake(
            **{"ci.rules": [{"type": "workflows", "parameters": {"workflows": []}}]}
        )
        result = ci.observe(client, HEAD, "main")
        self.assertFalse(result.expected.known)
        self.assertEqual(result.coverage.gaps[0].reason, "unsupported")

    def test_target_with_slash_is_kept_and_unsafe_characters_quoted(self):
        client = fake()
        ci.observe(client, HEAD, "release/1.0#x")
        paths = [p for op, p in client.calls if op in ("ci.rules", "ci.branch")]
        self.assertCountEqual(
            paths, ["rules/branches/release/1.0%23x", "branches/release/1.0%23x"]
        )


class Partial(unittest.TestCase):
    def test_sources_overlap_with_stable_gap_order_and_no_extra_requests(self):
        started = Barrier(5, timeout=5)

        class Concurrent(Fake):
            def _get(self, operation, path):
                if operation != "ci.jobs":
                    started.wait()
                return super()._get(operation, path)

        client = Concurrent(
            **{
                "ci.workflow_runs": ([run_row(1), run_row(2, attempt=2)], False),
                "ci.jobs": ForgeError("jobs unavailable"),
                "ci.check_runs": ([check(5, "lint")], False),
                "ci.statuses": ForgeError("status unavailable (403)"),
                "ci.rules": ForgeError("rules unavailable (404)"),
                "ci.branch": ForgeError("protection unavailable (429)"),
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertEqual(
            [(g.source, g.reason) for g in result.coverage.gaps],
            [
                ("runs", "partial"),
                ("attempts", "unavailable"),
                ("check_runs", "partial"),
                ("statuses", "forbidden"),
                ("required", "not_found"),
                ("required", "rate_limited"),
            ],
        )
        self.assertFalse(result.expected.known)
        self.assertEqual([c.name for c in result.checks], ["lint"])
        self.assertCountEqual([op for op, _ in client.calls], list(client.routes))
        self.assertIn(("ci.jobs", "actions/runs/2/jobs?filter=all"), client.calls)

    def test_incomplete_pages_keep_rows_and_flag_the_source(self):
        client = fake(**{"ci.check_runs": ((check(1, "a"),), False)})
        result = ci.observe(client, HEAD, "main")
        self.assertEqual([c.name for c in result.checks], ["a"])
        self.assertFalse(result.coverage.complete)
        self.assertFalse(result.coverage.complete_for("check_runs"))
        self.assertTrue(result.coverage.complete_for("statuses"))
        self.assertEqual(result.coverage.gaps[0].reason, "partial")

    def test_each_failure_kind_maps_to_a_reason(self):
        cases = {
            "GitHub rejected request (403)": ("forbidden", False),
            "GitHub rejected request (401)": ("forbidden", False),
            "GitHub rejected request (404)": ("not_found", False),
            "GitHub rejected request (429)": ("rate_limited", False),
            "GitHub rejected request (422)": ("unavailable", False),
            "GitHub result unavailable": ("uncertain", True),
        }
        for message, (reason, uncertain) in cases.items():
            with self.subTest(message):
                err = ForgeError(message, uncertain=uncertain)
                result = ci.observe(fake(**{"ci.statuses": err}), HEAD, "main")
                self.assertEqual(result.coverage.gaps, (ci.Gap("statuses", reason),))
                self.assertEqual(result.checks, ())

    def test_one_failed_source_does_not_hide_another(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "boom", conclusion="failure")],
                "ci.statuses": ForgeError("GitHub rejected request (429)"),
            }
        )
        result = ci.observe(client, HEAD, "main")
        self.assertEqual(
            [(c.name, c.state) for c in result.checks], [("boom", "failed")]
        )
        self.assertFalse(result.coverage.complete_for("statuses"))
        self.assertTrue(result.coverage.complete_for("check_runs"))

    def test_observing_only_reads(self):
        client = fake(
            **{
                "ci.check_runs": [check(1, "a", run=5)],
                "ci.workflow_runs": [run_row(5)],
            }
        )
        ci.observe(client, HEAD, "main")
        self.assertTrue(client.calls)
        self.assertEqual(
            sorted({op for op, _ in client.calls}),
            [
                "ci.branch",
                "ci.check_runs",
                "ci.rules",
                "ci.statuses",
                "ci.workflow_runs",
            ],
        )

    def test_empty_head_is_complete_and_empty(self):
        result = ci.observe(fake(), HEAD, "main")
        self.assertEqual((result.checks, result.runs), ((), ()))
        self.assertTrue(result.coverage.complete)
        self.assertTrue(result.expected.known)


if __name__ == "__main__":
    unittest.main()

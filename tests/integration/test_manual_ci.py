"""Offline Actions evidence through queue inspection and publication."""

import json
from base64 import b64encode
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.core.api import Refused
from tests.integration import test_landing_run
from tests.integration.test_review_landing import BASE, HEAD, PublicationFixture

WORKFLOW = ".github/workflows/checks.yml"

CONFIG = json.dumps(
    {
        "managed": {
            "environment": {
                "AOS_REVIEW_FINDINGS_ONLY": "security",
                "AOS_MERGE_ASIS_CI": "yes",
                "AOS_MERGE_CI_START": "manual",
                "AOS_MERGE_CI_WORKFLOW": WORKFLOW,
                "AOS_MERGE_CI_JOBS": "tests",
            }
        }
    }
)


class ManualCI(PublicationFixture):
    def setUp(self):
        super().setUp()
        forge = self.forge
        forge.row.update(
            headRepository={"id": forge.repository_id}, headRefName="fix/ci"
        )
        self.commit = forge.row["last"]["nodes"][0]["commit"]
        self.rollup = self.commit["statusCheckRollup"]
        self.commit["statusCheckRollup"] = None
        identity = {"full_name": forge.repo, "node_id": forge.repository_id}
        success = {
            "status": "completed",
            "conclusion": "success",
            "head_sha": HEAD,
            "run_attempt": 2,
        }
        self.run_row = {
            **success,
            "id": 12,
            "run_number": 4,
            "event": "workflow_dispatch",
            "path": WORKFLOW,
            "repository": identity,
            "head_repository": identity,
            "head_branch": "fix/ci",
        }
        self.runs = [self.run_row]
        self.job = {**success, "run_id": 12, "name": "tests"}
        self.jobs = [self.job]
        self.config = CONFIG
        self.workflow = "workflow"
        original = forge.api

        def api(path, *args, **kwargs):
            if path == f"repos/{forge.repo}":
                return {"default_branch": "main"}
            if "config.jsonc?" in path or WORKFLOW in path:
                if "config.jsonc?" in path:
                    self.assertTrue(path.endswith("?ref=" + BASE))
                    content = self.config
                else:
                    content = (
                        self.workflow if path.endswith("?ref=" + HEAD) else "workflow"
                    )
                raw = content.encode()
                return {
                    "type": "file",
                    "encoding": "base64",
                    "content": b64encode(raw).decode(),
                    "size": len(raw),
                }
            if "/actions/workflows/" in path:
                self.assertIn(
                    f"/checks.yml/runs?event=workflow_dispatch&branch=fix%2Fci&head_sha={HEAD}",
                    path,
                )
                return {"total_count": len(self.runs), "workflow_runs": self.runs}
            if "/actions/runs/" in path:
                self.assertIn("/runs/12/attempts/2/jobs?", path)
                return {"total_count": len(self.jobs), "jobs": self.jobs}
            return original(path, *args, **kwargs)

        forge.api = api

    def ready(self, status):
        with (
            patch("aos.cli.lookup", return_value="node"),
            patch("aos.plugins.landing.commands.ready.GitHub", return_value=self.forge),
        ):
            result = CliRunner().invoke(
                cli,
                [
                    "--repo-root",
                    str(self.operator.store.directory.parent),
                    "--as",
                    "d",
                    "e-d",
                    "--json",
                    "pr",
                    "landing",
                    "ready",
                    "--repo",
                    self.forge.repo,
                ],
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, status, result.output)
        return json.loads(result.stdout)

    def blocked(self, reason):
        with self.assertRaisesRegex(Refused, reason):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)

    def test_empty_success_rollup_requires_manual_proof(self):
        self.commit["statusCheckRollup"] = self.rollup
        self.rollup["contexts"]["nodes"] = []
        self.rollup["contexts"]["totalCount"] = 0
        self.assertEqual(self.ready(0)["data"]["batch"][0]["ci"]["run"], 12)
        self.runs.clear()
        self.ready(1)

    def test_ready_and_merge_require_same_latest_success(self):
        self.assertEqual(
            self.ready(0)["data"]["batch"][0]["ci"],
            {"state": "manual", "run": 12, "attempt": 2},
        )
        self.runs.append(
            {**self.run_row, "id": 13, "run_number": 5, "conclusion": "failure"}
        )
        answer = self.ready(1)
        self.assertEqual(answer["code"], "landing.manual_ci_required.failed")
        self.assertIn("gh run view 13", answer["next"]["cmd"])
        self.claim()
        self.blocked("failed")
        self.runs.pop()
        self.forge.row["mergeStateStatus"] = "BLOCKED"
        self.blocked("not_ready")
        self.forge.row["mergeStateStatus"] = "CLEAN"
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        self.assertEqual(self.forge.put_count, 1)

    def test_workflow_child_preserves_recovery_without_repolling(self):
        self.claim()
        self.run_row["status"] = "queued"
        result = test_landing_run.LandingRun.invoke(
            self, "--publish", "--wait", "60", code=1
        )
        self.assertEqual(result["code"], "landing.manual_ci_required.pending")
        self.assertIn("gh run view 12", result["next"]["cmd"])
        self.assertEqual(self.forge.graphql_reads, 1)
        self.assertEqual(self.forge.put_count, 0)

    def test_rollup_appearing_during_actions_read_stops_publication(self):
        self.claim()
        original = self.forge.api

        def api(path, *args, **kwargs):
            if "/jobs?" in path:
                self.commit["statusCheckRollup"] = self.rollup
                self.rollup["state"] = "FAILURE"
            return original(path, *args, **kwargs)

        self.forge.api = api
        self.blocked("changed_during_read")

    def test_newer_failed_rerun_on_older_dispatch_conflicts(self):
        self.claim()
        self.run_row["updated_at"] = "2026-12-17T10:00:00Z"
        older = {
            **self.run_row,
            "id": 11,
            "run_number": 3,
            "conclusion": "failure",
            "updated_at": "2026-12-17T10:01:00Z",
        }
        self.runs.append(older)
        self.blocked("conflict")
        older["updated_at"] = "2026-12-17T09:59:00Z"
        self.assertEqual(self.run_merge(False).code, "read")

    def test_partial_or_mismatched_evidence(self):
        self.claim()
        for data, key, value, reason in (
            (self.run_row, "head_sha", BASE, "mismatch"),
            (self.run_row, "path", "other.yml", "mismatch"),
            (self.run_row, "head_branch", "other", "mismatch"),
            (
                self.run_row,
                "head_repository",
                {"full_name": "fork/project"},
                "mismatch",
            ),
            (self.run_row, "status", "queued", "pending"),
            (self.job, "name", "other", "missing_job"),
            (self.job, "run_attempt", 1, "job_conflict"),
            (self.job, "conclusion", "failure", "job_conflict"),
        ):
            with self.subTest(key=key), patch.dict(data, {key: value}):
                self.blocked(reason)
        self.runs.clear()
        self.blocked("missing")

    def test_no_self_authorization_or_override_of_rollup(self):
        self.claim()
        self.commit["statusCheckRollup"] = self.rollup
        self.rollup["state"] = "FAILURE"
        self.blocked("failed")
        self.commit["statusCheckRollup"] = None
        self.workflow = "edited"
        self.blocked("workflow_changed")
        self.config = CONFIG.replace('"manual"', '"auto"')
        self.blocked("green_ci_required.missing")
        self.config = "{}"
        self.blocked("green_ci_required.missing")

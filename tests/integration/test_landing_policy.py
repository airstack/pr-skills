"""Use the actual landing path with an intervening first merge and a pinned second PR."""

from base64 import b64encode
from pathlib import Path
from unittest.mock import patch

from aos.core.api import Refused
from aos.plugins.landing import validation
from tests.integration.test_review_landing import BASE, HEAD, PublicationFixture

TIP = "9" * 40


class AsIs(PublicationFixture):
    def setUp(self):
        super().setUp()
        self.config = {"AOS_MERGE_ASIS_CI": "yes", "AOS_MERGE_CI_START": "manual"}
        self.tip = self.forge.branch_tip = self.forge.row["baseRefOid"] = TIP
        self.commit = self.forge.row["last"]["nodes"][0]["commit"]
        self.changed = [{"filename": "other.py"}]
        self.old_name = None
        self.deltas = 0
        original = self.forge.api

        def api(path, *args, **kwargs):
            if "pr-skills.env" in path:
                self.assertTrue(path.endswith("?ref=" + self.forge.branch_tip))
                values = {**self.config, "AOS_REVIEW_FINDINGS_ONLY": "security"}
                raw = "\n".join(
                    f'{name}="{value}"' for name, value in values.items()
                ).encode()
                return {
                    "type": "file",
                    "encoding": "base64",
                    "size": len(raw),
                    "content": b64encode(raw).decode(),
                }
            if path.endswith(f"/compare/{BASE}...{self.tip}?per_page=1"):
                self.deltas += 1
                return {
                    "base_commit": {"sha": BASE},
                    "merge_base_commit": {"sha": BASE},
                    "status": "ahead",
                    "files": self.changed,
                }
            row = original(path, *args, **kwargs)
            if path.endswith("/pulls/7") and not self.forge.closed:
                row["base"]["sha"] = getattr(self, "cached", self.tip)
            if "/files?" in path and self.old_name is not None:
                row[0].update(status="renamed", previous_filename=self.old_name)
            return row

        self.forge.api = api

    def blocked(self, reason):
        with self.assertRaisesRegex(Refused, reason):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)

    def test_cached_pr_views_use_live_policy_and_delta(self):
        self.cached = self.forge.row["baseRefOid"] = BASE
        self.claim()
        self.changed = [{"filename": "file100.md"}]
        self.blocked("refresh_base_and_review")
        self.changed = [{"filename": "independent"}]
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")

    def test_changed_merge_base_requires_refresh(self):
        self.cached = self.forge.row["baseRefOid"] = BASE
        original = self.forge.api

        def api(path, *args, **kwargs):
            if path.endswith(f"/compare/{BASE}...{HEAD}?per_page=1"):
                return {"merge_base_commit": {"sha": "8" * 40}}
            return original(path, *args, **kwargs)

        self.forge.api = api
        self.claim()
        self.blocked("refresh_base_and_review")

    def test_matching_pr_views_cannot_override_newer_branch_tip(self):
        self.claim()
        self.forge.branch_tip = "1" * 40
        self.blocked("refresh_base_and_review")

    def test_manual_allows_absent_ci_with_explicit_opt_out_only_for_clean_head(self):
        self.claim()
        self.commit["statusCheckRollup"] = None
        self.blocked("manual_ci_required")
        self.config["AOS_MERGE_ASIS_CI"] = "no"
        self.forge.row["mergeStateStatus"] = "BLOCKED"
        self.blocked("not_ready")
        self.forge.row["mergeStateStatus"] = "CLEAN"
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        self.assertEqual(self.forge.put_count, 1)

    def test_exempt_paths_preserve_failed_checks_and_both_sides_of_rename(self):
        self.claim()
        self.config["AOS_MERGE_NOCI_PATHS"] = "*.md"
        for status in ("FAILURE", "PENDING"):
            self.commit["statusCheckRollup"]["state"] = status
            self.blocked("manual_ci_required")
        self.commit["statusCheckRollup"] = None
        self.old_name = "other/readme.md"
        self.blocked("manual_ci_required")
        self.old_name = ""
        self.blocked("incomplete_files")
        self.old_name = None
        self.config["AOS_MERGE_NOCI_PATHS"] = "file[0-9].md file??.md"
        self.blocked("manual_ci_required")  # Page two carries file100.md.
        self.config["AOS_MERGE_NOCI_PATHS"] = "*.md"
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")

    def test_only_verified_independent_base_delta_passes_strict_policy(self):
        self.claim()
        self.config["AOS_MERGE_RISK_PATHS"] = "scripts/*guard*"
        for old in ("file100.md", "scripts/guard/run.sh"):
            self.changed = [{"filename": "moved", "previous_filename": old}]
            self.blocked("refresh_base_and_review")
        self.changed = [{"filename": "large"}] * 300
        self.blocked("incomplete_base_files")
        self.changed = [{"filename": "new", "status": "renamed"}]
        self.blocked("incomplete_base_files")
        self.changed = [{"filename": "independent"}]
        self.forge.row["baseRefOid"] = "1" * 40
        self.blocked("refresh_base_and_review")
        self.forge.row["baseRefOid"] = TIP
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        self.assertEqual(self.deltas, 6)

    def test_generated_guard_survives_noci_and_manual_mode(self):
        self.claim()
        self.config.update(
            AOS_GENERATED_PATHS="file100.md generated/*",
            AOS_GENERATED_INPUTS="tools/*",
            AOS_GENERATED_CI="yes",
            AOS_MERGE_NOCI_PATHS="*.md",
        )
        self.commit["statusCheckRollup"] = None
        self.changed = [{"filename": "generated/another"}]
        self.blocked("generated_refresh_required")
        self.config["AOS_MERGE_ASIS_CI"] = "no"
        self.config["AOS_GENERATED_MATCH"] = "file"
        self.assertEqual(self.run_merge(False).code, "read")
        self.changed = [{"filename": "tools/make"}]
        self.blocked("generated_refresh_required")
        self.changed = [{"filename": "file100.md"}]
        self.blocked("generated_refresh_required")
        self.config["AOS_GENERATED_EXCEPT"] = "file100.md"
        self.assertEqual(self.run_merge(False).code, "read")
        self.config["AOS_GENERATED_MATCH"] = "never"
        self.blocked("invalid_policy")

    def test_approvals_bind_the_current_tip_while_review_keeps_merge_base(self):
        self.config["AOS_VERIFY_CMD"] = "verify"
        args = (self.operator, self.forge, Path("."), 7, HEAD, [42], self.plan)
        job = validation.validate(*args, None)
        self.assertEqual(job.data["preview"]["base"], TIP)
        with patch("aos.plugins.landing.gates.execute"):
            self.assertEqual(
                validation.validate(*args, job.data["gate_key"]).code, "committed"
            )
        self.claim()
        self.assertEqual(self.run_merge(False).code, "read")
        self.tip = self.forge.branch_tip = self.forge.row["baseRefOid"] = "1" * 40
        self.assertEqual(
            self.run_merge(True).code, "landing.local_gate_evidence_required"
        )
        self.assertEqual(self.forge.put_count, 0)

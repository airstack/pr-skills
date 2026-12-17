"""Same-code retargets, ordinary tip movement and uncertain outbound writes."""

import msgspec

from aos.core.api import Refused
from aos.plugins.landing import destination
from tests.integration.test_review_landing import (
    HEAD,
    MergeForge,
    PublicationFixture,
    connection,
)


class Development(MergeForge):
    default = target = "development"


class IntegrationBranch(Development):
    default = "main"
    allowed = "development"

    def api(self, path, *args, **kwargs):
        if self.closed and path.endswith("/issues/42"):
            return {"number": 42, "state": "open"}
        return super().api(path, *args, **kwargs)


class BranchPolicy(PublicationFixture):
    forge_type = Development

    def lease(self):
        return msgspec.json.decode(self.root.state.read("landing/lease")[1])

    def test_default_need_not_be_named_main(self):
        self.claim()
        lease = self.lease()
        self.assertEqual(lease["repository_id"], "node")
        self.assertEqual(lease["target"], "development")
        self.assertEqual(lease["issues"], [42])
        result = self.run_merge(True)
        self.assertEqual(result.code, "merged_pending_reconciliation")
        receipt = self.lease()["receipt"]
        self.assertEqual(receipt["target"], "development")
        self.assertEqual(receipt["merge_sha"], "9" * 40)
        self.assertEqual(receipt["open_issues"], [])
        self.assertEqual(self.forge.put_count, 1)

    def test_same_sha_retarget_before_intent_requires_new_review(self):
        self.claim()
        self.forge.target = self.forge.row["baseRefName"] = "next"
        with self.assertRaisesRegex(Refused, "target_not_allowed"):
            self.run_merge(True)
        # Even a new policy that now permits this branch cannot transfer a review.
        self.forge.allowed = "next"
        self.assertEqual(self.run_merge(True).code, "review.stale_inputs")
        self.assertEqual(self.forge.put_count, 0)
        self.assertEqual(self.lease()["phase"], "claimed")

    def test_reply_sha_survives_an_unavailable_post_merge_read(self):
        self.claim()
        original = self.forge.api

        def api(path, *args, **kwargs):
            if self.forge.closed and path.endswith("/pulls/7"):
                raise TimeoutError
            return original(path, *args, **kwargs)

        self.forge.api = api
        with self.assertRaisesRegex(OSError, "requires reconciliation"):
            self.run_merge(True)
        self.assertEqual(self.lease()["observed"]["reply_sha"], "9" * 40)
        self.ok(self.root, "seat.retire", seat="m", execution="e-m", evidence="stopped")
        result = self.root.provider_call(
            "landing.reconcile",
            {
                "pr": 7,
                "head": HEAD,
                "generation": 1,
                "target": "development",
                "repository_id": "node",
                "outcome": "merged",
                "merge_sha": "1" * 40,
            },
        )
        self.assertEqual(result.code, "landing.commit_mismatch")
        self.assertEqual(self.forge.put_count, 1)

    def test_retarget_during_put_never_issues_a_receipt(self):
        self.claim()
        original = self.forge.api

        def api(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if kwargs.get("method") == "PUT":
                self.forge.target = "other"
            return result

        self.forge.api = api
        with self.assertRaisesRegex(OSError, "requires reconciliation"):
            self.run_merge(True)
        lease = self.lease()
        self.assertEqual(lease["target"], "development")
        self.assertEqual(lease["observed"]["target"], "other")
        self.assertNotIn("receipt", lease)
        self.assertEqual(lease["phase"], "uncertain")

        self.ok(self.root, "seat.retire", seat="m", execution="e-m", evidence="stopped")
        for target, repo_id, code in (
            ("other", "node", "landing.destination_mismatch"),
            ("development", "changed", "landing.destination_mismatch"),
            ("development", "node", "committed"),
        ):
            self.forge.target, self.forge.repository_id = target, repo_id
            found = destination.inspect(self.forge, 7, HEAD)
            result = self.root.provider_call(
                "landing.reconcile", dict(found, pr=7, head=HEAD, generation=1)
            )
            self.assertEqual(result.code, code)
        self.assertEqual(self.forge.put_count, 1)


class NonDefault(PublicationFixture):
    forge_type = IntegrationBranch

    def test_explicit_target_can_leave_an_issue_open(self):
        self.claim()
        self.forge.row["closingIssuesReferences"] = connection()
        result = self.run_merge(True)
        self.assertEqual(result.code, "merged_pending_reconciliation")
        self.assertEqual(result.data["target"], "development")
        self.assertEqual(result.data["open_issues"], [42])

    def test_untrusted_branch_cannot_authorize_itself(self):
        self.claim()
        original = self.forge.api

        def api(path, *args, **kwargs):
            if path.endswith("git/ref/heads/main"):
                return {"ref": "refs/heads/main", "object": {"sha": "e" * 40}}
            if "pr-skills.env" in path:
                self.assertTrue(path.endswith("?ref=" + "e" * 40))
                self.forge.allowed = None
            return original(path, *args, **kwargs)

        self.forge.api = api
        from aos.plugins.rounds.github import observe

        self.assertFalse(observe(self.forge, 7, [42], HEAD).target_allowed)
        with self.assertRaisesRegex(Refused, "target_not_allowed"):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)

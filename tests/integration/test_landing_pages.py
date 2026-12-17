"""Exercise long PRs through the same provider and claim checks as a one-page PR."""

from unittest.mock import patch

from aos.core.api import Refused
from aos.plugins.landing import pagination, preflight
from tests.integration.test_review_landing import HEAD, PublicationFixture, connection


class LongPR(PublicationFixture):
    def setUp(self):
        super().setUp()
        self.claim()
        row = self.forge.row
        stamp = "2026-12-11T00:00:00Z"

        def discussion(key, i):
            return {
                "url": f"https://github.com/example/project/pull/7#{key}-{i}",
                "author": {"login": "reader"},
                "body": "note",
                "createdAt" if key == "issuecomment" else "submittedAt": stamp,
                "updatedAt": stamp,
            }

        row["comments"] = connection(
            *(discussion("issuecomment", i) for i in range(1, 101)),
            row["comments"]["nodes"][0],
        )
        row["reviews"] = connection(
            *(discussion("pullrequestreview", i) for i in range(1, 102))
        )
        row["reviewThreads"] = connection(*({"isResolved": True} for _ in range(201)))
        row["commits"] = connection(
            *({"commit": {"oid": f"{i:040x}", "message": "work"}} for i in range(100)),
            row["commits"]["nodes"][0],
        )
        self.rollup = row["last"]["nodes"][0]["commit"]["statusCheckRollup"]
        self.rollup["contexts"] = connection(
            *({"__typename": "StatusContext", "state": "SUCCESS"} for _ in range(100)),
            self.rollup["contexts"]["nodes"][0],
        )

    def test_signoff_and_head_on_later_pages_with_different_connection_lengths(self):
        self.assertEqual(self.run_merge(False).code, "read")
        # The third read needs only threads. Every response is then checked again.
        self.assertEqual(self.forge.graphql_reads, 6)
        self.assertEqual(self.forge.put_count, 0)
        row = self.forge.row
        row["closingIssuesReferences"] = connection(
            *(
                {
                    "number": n,
                    "state": "OPEN",
                    "repository": {"nameWithOwner": self.forge.repo},
                }
                for n in range(1, 102)
            )
        )
        row["body"] = "\n".join(f"Fixes #{n}" for n in range(1, 102))
        _, complete = pagination.read(self.forge, 7, HEAD)
        preflight.closing(complete, self.forge.repo, range(1, 102))
        with self.assertRaisesRegex(Refused, "closing_intent_mismatch"):
            preflight.closing(complete, self.forge.repo, range(1, 101))

    def test_late_manual_ci_failure_or_open_thread_prevents_any_write(self):
        last = self.rollup["contexts"]["nodes"][-1]
        last["conclusion"] = "FAILURE"
        with (
            patch.object(
                preflight, "policy", return_value={"AOS_MERGE_CI_START": "manual"}
            ),
            self.assertRaisesRegex(Refused, "manual_ci_required"),
        ):
            self.run_merge(True)
        last["conclusion"] = "SUCCESS"
        self.forge.row["reviewThreads"]["nodes"][-1]["isResolved"] = False
        with self.assertRaisesRegex(Refused, "unresolved_reviews"):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)

    def test_unstable_or_duplicate_pages_never_produce_an_intent(self):
        original = self.forge.page

        def corrupt(payload):
            row = original(payload)
            if self.forge.graphql_reads == 2:
                if bad == "cursor":
                    row["reviewThreads"]["pageInfo"]["endCursor"] = "reviewThreads-100"
                if bad == "identity":
                    row["comments"]["nodes"][0]["id"] = "comments-0"
                if bad == "count":
                    row["reviews"]["totalCount"] += 1
                if bad == "base":
                    row["baseRefOid"] = "1" * 40
            if bad == "edit" and self.forge.graphql_reads == 6:
                row["comments"]["nodes"][0]["body"] = "edited at the same head"
            return row

        with patch.object(self.forge, "page", side_effect=corrupt):
            for bad, error in (
                ("cursor", "invalid_cursor"),
                ("identity", "duplicate_or_invalid_node"),
                ("count", "incomplete_github_page"),
                ("base", "changed_during_read"),
                ("edit", "changed_during_read"),
            ):
                self.forge.graphql_reads = 0
                with self.subTest(bad=bad), self.assertRaisesRegex(Refused, error):
                    self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)
        self.assertEqual(self.ok(self.root, "landing.status", pr=7)["phase"], "claimed")

    def test_timeout_size_and_request_limits_stop_before_preparation(self):
        with (
            patch.object(pagination, "monotonic", side_effect=[0, 0, 31]),
            self.assertRaisesRegex(Refused, "read_timeout"),
        ):
            self.run_merge(True)
        with (
            patch.object(pagination, "MAX_BYTES", 1),
            self.assertRaisesRegex(Refused, "response_too_large"),
        ):
            self.run_merge(True)
        self.forge.row["comments"]["totalCount"] = 1001
        with self.assertRaisesRegex(Refused, "page_budget"):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)

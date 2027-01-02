"""Dispatch lost its response. Inspection is strictly read-only."""

from dataclasses import replace
import json
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from aos.adapters.github import Github, APIError
from aos.core import claims
from aos.core.actions import Action
from aos.sdk import Attempt

HEAD = "a" * 40


class GithubRecovery(unittest.TestCase):
    def attempt(self, kind, **params):
        resource = "issue" if kind == "issue triage" else "pr"
        payload = dict(
            kind=kind,
            repo="org/project",
            repo_id=9,
            resource="9/" + resource + "/11",
            topic=resource + ":org/project#12",
            head=HEAD,
            account="Operator",
            params=params,
        )
        return Attempt(
            "op",
            1,
            1,
            "uncertain",
            "other/pid/1/1",
            json.dumps(payload),
            0,
            claims.BOOT,
        )

    def lost(self, attempt, response, *more):
        client = Mock(side_effect=[APIError("HTTP 503"), dict(id=9), response, *more])
        adapter = Github(None, client=client)
        self.assertEqual(adapter.execute(attempt, 2).status, "uncertain")
        outcome = adapter.inspect_action(attempt)
        self.assertEqual(len(client.call_args_list), 3 + len(more))
        for call in client.call_args_list[1:]:
            self.assertEqual(len(call.args), 1)
        return outcome, client.call_args.args[0]

    def candidate_attempt(self, kind, params, date="Tue, 01 Jan 2030 00:00:00 GMT"):
        action = Action(kind, "github", "main", "pr:org/project#12", "org/project",
                        9, "Operator", params, echo="object" if kind == "pr create" else "checks")

        def reply(row):
            headers = f"HTTP/2.0 200 OK\r\nDate: {date}\r\n\r\n" if date else ""
            return subprocess.CompletedProcess([], 0, (headers + json.dumps(row)).encode(), b"")

        target = dict(sha=HEAD) if kind == "pr create" else dict(id=11, head=dict(sha=HEAD))
        with patch("subprocess.run", side_effect=[reply(dict(id=9)), reply(dict(login="operator")), reply(target)]):
            candidate = Github(None).candidate(action)
        return self.attempt(kind, **candidate.get("params", params))

    def test_create_after_preflight(self):
        params = dict(branch="feat/a", base="main", title="Title", body="Work")
        attempt = self.candidate_attempt("pr create", params)
        old = dict(number=34, head=dict(sha=HEAD), base=dict(ref="main"), user=dict(login="operator"),
                   title="Title", body="Work", state="closed", created_at="2029-12-31T23:59:59Z")
        self.assertEqual(self.lost(attempt, [old])[0].status, "uncertain")
        for state in ("open", "closed"):
            for second in "01":
                new = dict(old, number=35, state=state, created_at=f"2030-01-01T00:00:0{second}Z")
                self.assertEqual(self.lost(attempt, [old, new])[0].proof, "pr:org/project#35")
            self.assertEqual(self.lost(attempt, [dict(old, state=state)])[0].status, "uncertain")
            self.assertEqual(self.lost(attempt, [new, dict(new, number=36)])[0].status, "uncertain")

    def test_manual_status_after_preflight(self):
        params = dict(state="success", description="tested", context="ci")
        attempt = self.candidate_attempt("pr tests publish", params)
        row = dict(params, id=1, creator=dict(login="operator"), created_at="2030-01-01T00:00:01Z")
        for second in "01":
            self.assertEqual(self.lost(attempt, [row | dict(created_at=f"2030-01-01T00:00:0{second}Z")])[0].status,
                             "confirmed")
        for change in (dict(created_at="2029-12-31T23:59:59Z"), dict(created_at=None), dict(creator=None), dict(creator=dict(login="other"))):
            with self.subTest(change=change):
                self.assertEqual(self.lost(attempt, [row | change])[0].status, "uncertain")
        for op in (attempt, self.attempt("pr tests publish", **params)):
            result, _ = self.lost(op, [row, dict(row, id=2)])
            self.assertEqual((result.status, result.proof), ("confirmed", "success · 1"))
        for date in ("", "invalid"):
            missing = self.candidate_attempt("pr tests publish", params, date=date)
            result = Github(None, client=Mock()).inspect_action(missing)
            self.assertEqual(result.status, "uncertain")
            self.assertIn("No usable GitHub time was saved", result.proof)

    def test_v0103_create(self):
        attempt = self.attempt(
            "pr create", branch="feat/a", base="main", title="Title", body="Work"
        )
        row = dict(
            number=35,
            head=dict(sha=HEAD),
            base=dict(ref="main"),
            user=dict(login="operator"),
            title="Title",
            body="Work",
        )
        result, path = self.lost(attempt, [row])
        self.assertEqual(result.proof, "pr:org/project#35")
        self.assertIn("pulls?head=org%3Afeat%2Fa", path)
        self.assertEqual(
            self.lost(attempt, [dict(row, head=dict(sha="b" * 40))])[0].status,
            "uncertain",
        )

    def test_reviews(self):
        for kind, state in (
            ("pr approve", "APPROVED"),
            ("pr review", "COMMENTED"),
            ("pr request-changes", "CHANGES_REQUESTED"),
            ("pr request-changes", "COMMENTED"),
        ):
            comment = dict(as_comment=True) if (kind, state) == ("pr request-changes", "COMMENTED") else {}
            attempt = self.attempt(kind, body="review", **comment)
            row = dict(
                commit_id=HEAD,
                id=1,
                user=dict(login="operator"),
                body="review",
                state=state,
            )
            result, path = self.lost(attempt, [row])
            self.assertEqual(result.status, "confirmed")
            self.assertIn("pulls/12/reviews", path)
            for changed in (
                dict(commit_id="b" * 40),
                dict(user=dict(login="other")),
                dict(body="other"),
                dict(state="DISMISSED"),
            ):
                self.assertEqual(
                    self.lost(attempt, [row | changed])[0].status, "uncertain"
                )

    def test_review_after_the_first_hundred(self):
        attempt = self.attempt("pr review", body="review")
        row = dict(commit_id=HEAD, id=101, user=dict(login="operator"), body="review", state="COMMENTED")
        client = Mock(side_effect=[dict(id=9), [dict(row, body="other")] * 100, [row]])
        outcome = Github(None, client=client).inspect_action(attempt)
        self.assertEqual((outcome.status, outcome.review_id), ("confirmed", 101))
        self.assertTrue(client.call_args.args[0].endswith("&page=2"))

    def test_equal_reviews_before_the_first_hundred_do_not_match(self):
        from aos.core import verdicts

        stamp = lambda n: verdicts.stamp("approved", "", f"{n:032x}", "review", native=True)
        attempt = self.attempt("pr approve", body=stamp(101))
        row = lambda n: dict(commit_id=HEAD, id=n, user=dict(login="operator"), body=stamp(n), state="APPROVED")
        first = [row(n) for n in range(1, 101)]
        for second, expected in (([row(101)], ("confirmed", 101)), ([row(102)], ("uncertain", None))):
            client = Mock(side_effect=[dict(id=9), first, second])
            outcome = Github(None, client=client).inspect_action(attempt)
            self.assertEqual((outcome.status, outcome.review_id), expected)

    def test_v0103_status(self):
        params = dict(state="success", description="tested", context="ci")
        attempt = self.attempt("pr tests publish", **params)
        result, path = self.lost(attempt, [dict(params, id=1, creator=dict(login="operator"))])
        self.assertIn(f"commits/{HEAD}/statuses", path)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(
            self.lost(attempt, [dict(params, id=2, creator=dict(login="operator"), context="other")])[0].status,
            "uncertain",
        )

    def test_triage(self):
        attempt = self.attempt("issue triage", labels=["one", "two"])
        for names, expected in [
            (["one", "two", "three"], "confirmed"),
            (["two"], "uncertain"),
        ]:
            result, path = self.lost(
                attempt, dict(id=11, labels=[dict(name=n) for n in names])
            )
            self.assertIn("issues/12", path)
            self.assertEqual(result.status, expected)

    def test_only_finished_sender_and_elapsed_deadline_settle_negative_merges(self):
        attempt = self.attempt("pr merge", method="merge")
        row = dict(
            id=11,
            head=dict(sha=HEAD),
            base=dict(ref="main"),
            merged=False,
            state="open",
        )
        for remote in (
            row,
            dict(row, state="closed"),
            dict(row, merged=True, head=dict(sha="c" * 40)),
        ):
            result, path = self.lost(attempt, remote)
            self.assertEqual((result.status, result.settled), ("absent", True))
            self.assertIn("pulls/12", path)
        for pending in (
            replace(attempt, sender=claims.identity()),
            replace(attempt, until=time.monotonic() + 60),
        ):
            self.assertFalse(self.lost(pending, row)[0].settled)
        merged = dict(row, merged=True, merge_commit_sha="abc", merged_at="2026-01-01T00:00:09Z")
        train = dict(number=40, merged_at="2026-01-01T00:00:07Z", base=dict(ref="main"))
        self.assertEqual(self.lost(attempt, merged, [])[0].status, "confirmed")
        self.assertEqual(self.lost(attempt, merged, [dict(train, merged_at=merged["merged_at"])])[0].status,
                         "uncertain")
        result, path = self.lost(attempt, merged, [train])
        self.assertEqual((result.status, result.proof), ("absent", "merged through #40, not by this attempt"))
        self.assertIn(f"commits/{HEAD}/pulls", path)
        self.assertEqual(self.lost(attempt, merged, APIError("HTTP 503"))[0].status, "uncertain")
        # GitHub can show the merge before it shows the train.
        with patch("aos.adapters.github.settling", return_value=3):
            self.assertEqual(self.lost(attempt, merged, [])[0].status, "uncertain")
            self.assertEqual(self.lost(attempt, merged, [train])[0].status, "absent")
        self.assertFalse(self.lost(attempt, dict(row, id=99))[0].settled)

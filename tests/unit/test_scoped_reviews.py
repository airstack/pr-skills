"""Offline review projections use real Git objects and an in-memory forge."""

import shlex
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Barrier, current_thread
from types import SimpleNamespace
from unittest.mock import patch

import click

from aos.forge import Client, Collection, ForgeError, GitHub
from aos.forge.facts import Comment, Outcome, Review
from aos.forge.transport import DiffTooLarge
from aos.plugins.scoped import diff, reviews
from aos.plugins.scoped.runtime import Checkout


class Forge:
    def __init__(self):
        self.posts = []
        self.native = []
        self.account = "shared"
        self.pr = SimpleNamespace(number=3, author="shared")
        self.complete = True

    def pull(self, number):
        return self.pr

    def comments(self, number):
        return Collection(tuple(self.posts), self.complete)

    def reviews(self, number):
        return Collection(tuple(self.native), True)

    def viewer(self):
        return self.account

    def diff(self, pr):
        return "full patch"

    def _post(self, body):
        n = len(self.posts) + len(self.native) + 1
        return n, self.account, f"link/{n}", body, f"{n:04d}"

    def comment(self, pr, body, *, marker):
        item = Comment(*self._post(body))
        self.posts.append(item)
        return Outcome("observed", "inspect", item.url)

    def review(self, pr, event, body, *, marker):
        item = Review(
            *self._post(body),
            pr.head,
            "APPROVED" if event == "APPROVE" else "CHANGES_REQUESTED",
        )
        self.native.append(item)
        return Outcome("observed", "inspect", item.url)


class ScopedReviews(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.email=reader@example.org",
                "-c",
                "user.name=reader",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            cwd=self.root,
            text=True,
        ).strip()

    def add(self, subject, agent):
        (self.root / subject).write_text(subject)
        self.git("add", subject)
        parent = ["-p", self.api.pr.head] if hasattr(self.api.pr, "head") else []
        self.api.pr.head = self.git(
            "commit-tree",
            self.git("write-tree"),
            *parent,
            "-m",
            f"{subject}\n\nAOS-Agent: {agent}\nAOS-Skill: pr-reviewer",
        )
        return self.api.pr.head

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.api = Forge()
        self.git("init", "-q")
        self.api.pr.base = self.add("base", "author")
        self.first = self.add("first", "author")
        self.rules = {"regular": 1}
        for name, value in [
            ("reviews.forge", self.api),
            ("diff.forge", self.api),
            ("reviews.summary", {"unit": "passed"}),
            ("reviews.trusted", {}),
        ]:
            self.enterContext(patch("aos.plugins.scoped." + name, return_value=value))
        self.api.client = SimpleNamespace(root=self.root)
        self.api.repository = SimpleNamespace(name="org/repo")
        self.api.pr.labels = ()
        self.api.pr.target = "main"
        self.enterContext(
            patch(
                "aos.plugins.scoped.policy.trusted",
                side_effect=lambda root: {"review": {"require": self.rules}},
            )
        )

    def invoke(self, cmd, *args):
        return cmd.main(["3", *args], standalone_mode=False, obj=Checkout(self.root))

    def mapped(self, roles, *, actual=None):
        config = {
            "forge": {"accounts": {"github": {"default": "shared", "roles": roles}}}
        }
        self.enterContext(patch.object(reviews, "trusted", return_value=config))
        self.api.client = Client(self.root, "github.com", "org/repo")

        def resolve(config, tool, *, host, trusted_role):
            return {
                "login": reviews.accounts.selected(config, trusted_role=trusted_role)
            }

        def destination(client):
            routed = Forge()
            routed.client = client
            routed.repository = self.api.repository
            routed.posts, routed.native, routed.pr = (
                self.api.posts,
                self.api.native,
                self.api.pr,
            )
            routed.account = actual or client._env["login"]
            return routed

        self.enterContext(patch.object(reviews, "GitHub", side_effect=destination))
        return self.enterContext(
            patch.object(reviews.accounts, "resolve", side_effect=resolve)
        )

    def test_mapped_inferred_security_round_and_verdict(self):
        self.rules["security"] = 1
        self.mapped({"pr-reviewer": "peer", "pr-security-reviewer": "auditor"})
        for name, login in [("one", "peer"), ("two", "auditor")]:
            self.invoke(reviews.review, "--agent", name)
            self.assertEqual(self.api.posts[-1].author, login)
            verdict = self.invoke(reviews.approve, "--agent", name)
            self.assertEqual(self.api.native[-1].author, login)
        self.assertTrue(verdict["signoff"])
        self.assertEqual(self.api.posts[-1].author, "auditor")
        self.assertEqual(self.api.account, "shared")

    def test_mapped_anonymous_security_requires_disambiguation(self):
        self.mapped({"pr-reviewer": "peer", "pr-security-reviewer": "auditor"})
        with patch.object(reviews, "actor", return_value={}):
            brief = self.invoke(reviews.review, "--kind", "security")
            with self.assertRaisesRegex(click.UsageError, "--kind"):
                self.invoke(reviews.approve)
            self.invoke(reviews.approve, *shlex.split(brief["next"])[4:])
        self.assertEqual(self.api.native[-1].author, "auditor")

    def test_mapped_wrong_or_missing_login_never_posts(self):
        resolve = self.mapped({"pr-reviewer": "peer"}, actual="other")
        with self.assertRaisesRegex(click.ClickException, "does not match"):
            self.invoke(reviews.review, "--agent", "one")
        resolve.side_effect = reviews.accounts.AccountError("configure gh login")
        with self.assertRaisesRegex(click.ClickException, "configure gh"):
            self.invoke(reviews.review, "--agent", "one")
        self.assertFalse(self.api.posts)

    def test_mapped_security_fallback_and_current_bypass(self):
        self.mapped({"pr-reviewer": "peer"})
        self.invoke(reviews.review, "--agent", "one", "--kind", "security")
        self.assertEqual(self.api.posts[-1].author, "peer")
        with patch.object(reviews, "current_account", return_value=True):
            self.invoke(reviews.review, "--agent", "two")
        self.assertEqual(self.api.posts[-1].author, "shared")

    def test_parallel_reads_join_before_policy_and_publish(self):
        initial = Barrier(4, timeout=5)
        verdict = Barrier(5, timeout=5)
        reread = Barrier(2, timeout=5)
        brief = Barrier(2, timeout=5)
        workers = []
        original_summary = reviews.review_summary

        def synchronize():
            workers.append(current_thread())
            (initial, verdict, reread)[len(self.api.posts)].wait()

        def actor(person):
            synchronize()
            return dict(person, model="test-model")

        def pull(number):
            (initial, verdict)[len(self.api.posts)].wait()
            return self.api.pr

        def viewer():
            synchronize()
            return self.api.account

        def native(number):
            synchronize()
            return Forge.reviews(self.api, number)

        def comments(number):
            synchronize()
            return Forge.comments(self.api, number)

        def full_diff(pr):
            workers.append(current_thread())
            brief.wait()
            return "full patch"

        def evidence(*args, **kwargs):
            brief.wait()
            return {"unit": "passed"}

        def policy(*args, **kwargs):
            self.assertFalse(any(worker.is_alive() for worker in workers))
            return original_summary(*args, **kwargs)

        with (
            patch.object(reviews, "public_actor", side_effect=actor) as lookup,
            patch.object(self.api, "pull", side_effect=pull),
            patch.object(self.api, "viewer", side_effect=viewer) as account,
            patch.object(self.api, "reviews", side_effect=native) as reads,
            patch.object(self.api, "comments", side_effect=comments),
            patch.object(self.api, "diff", side_effect=full_diff),
            patch.object(reviews, "summary", side_effect=evidence),
            patch.object(reviews, "review_summary", side_effect=policy),
        ):
            self.invoke(reviews.review, "--agent", "reader")
            result = self.invoke(reviews.approve, "--agent", "reader")
        account.assert_called_once_with()
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(reads.call_count, 3)
        self.assertEqual(len(self.api.posts), 3)
        self.assertTrue(all("test-model" in post.body for post in self.api.posts))
        self.assertTrue(result["signoff"])

    def oversized(self):
        pr = self.api.pr
        pr.repository = self.api.repository
        pr.id = "PR_3"
        pr.state = "open"
        client = Client(self.root, "github.com", "org/repo")
        api = GitHub(client)
        api._repository = pr.repository
        api.pull = lambda number: pr
        self.api.diff = api.diff
        self.enterContext(
            patch.object(client, "request", side_effect=DiffTooLarge("oversized"))
        )
        return api

    def test_oversized_regular_and_cold_use_exact_merge_base(self):
        self.rules["security"] = 1
        self.oversized()
        pr = self.api.pr
        self.git("read-tree", pr.base)
        (self.root / "target-only").write_text("target")
        self.git("add", "target-only")
        pr.base = self.git(
            "commit-tree", self.git("write-tree"), "-p", pr.base, "-m", "target"
        )
        self.git("read-tree", self.first)
        for index in range(300):
            (self.root / f"file-{index}").write_text(f"change-{index}\n")
        self.git("add", "--", "file-*")
        pr.head = self.git(
            "commit-tree", self.git("write-tree"), "-p", self.first, "-m", "large"
        )
        (self.root / "file-1").write_text("uncommitted edit")
        patch_text = self.invoke(diff.diff)["diff"]
        self.assertEqual(patch_text.count("diff --git "), 301)
        self.assertIn("+change-299", patch_text)
        self.assertNotIn("target-only", patch_text)
        self.assertNotIn("uncommitted edit", patch_text)
        for name, phase in (("peer-reader", "peer"), ("security-reader", "cold")):
            brief = self.invoke(reviews.review, "--agent", name)
            self.assertEqual(brief["scope"], "full")
            self.assertEqual(brief["phase"], phase)
            self.assertEqual(brief["diff"], patch_text)
            verdict = self.invoke(reviews.approve, "--agent", name, "--head", pr.head)
            self.assertEqual(verdict["signoff"], phase == "cold")

    def test_oversized_missing_objects_and_moved_revisions_refuse_start(self):
        api = self.oversized()
        pr = self.api.pr
        pr.head = "a" * 40
        with self.assertRaisesRegex(ForgeError, "Fetch base"):
            self.invoke(reviews.review, "--agent", "peer-reader")
        pr.head = self.first
        for field in ("head", "base", "target"):
            api.pull = lambda number, field=field: SimpleNamespace(
                **{**vars(pr), field: "changed"}
            )
            with self.assertRaisesRegex(ForgeError, "revision changed"):
                self.invoke(
                    reviews.review,
                    "--agent",
                    "security-reader",
                    "--kind",
                    "security",
                    "--cold",
                )
        self.assertFalse(self.api.posts)

    def test_failed_diff_never_publishes_review_start(self):
        with (
            patch.object(self.api, "diff", side_effect=RuntimeError("diff failed")),
            self.assertRaisesRegex(RuntimeError, "diff failed"),
        ):
            self.invoke(reviews.review, "--agent", "reader")
        self.assertFalse(self.api.posts)

    def test_unknown_reader_fetches_viewer_once_for_matching_and_native_choice(self):
        with patch.object(reviews, "actor", return_value={}):
            self.invoke(reviews.review)
            with patch.object(self.api, "viewer", return_value="shared") as viewer:
                verdict = self.invoke(reviews.approve)
        self.assertEqual(verdict["publication"], "comment")
        viewer.assert_called_once_with()

    def test_unknown_reader_checks_account_once_for_correction_history(self):
        with patch.object(reviews, "actor", return_value={}):
            self.invoke(reviews.review)
            self.invoke(reviews.approve)
            fix = self.add("fix", "author")
            with patch.object(self.api, "viewer", return_value="shared") as viewer:
                self.invoke(reviews.approve, "--commit", fix)
            viewer.assert_called_once_with()

    def test_direct_handoff_only_after_current_signoff(self):
        self.rules["regular"] = 2
        self.invoke(reviews.review, "--agent", "first")
        partial = self.invoke(reviews.approve, "--agent", "first")
        self.assertNotIn("AOS signoff confirmed", partial["advice"])
        self.assertNotIn("pr merge", partial["next"])
        self.invoke(reviews.review, "--agent", "second")
        signed = self.invoke(reviews.approve, "--agent", "second")
        self.assertIn("AOS signoff confirmed", signed["advice"])
        self.assertIn("cannot satisfy native", signed["advice"])
        self.assertIn(f"aos pr merge 3 --head {self.first}", signed["next"])
        self.assertIn("Merge checks signoff", signed["next"])
        self.assertNotIn("pr status", signed["next"])
        from aos.core.output import render

        self.assertIn(signed["next"], render("pr.approve", signed))

    def test_failed_signoff_publication_does_not_recommend_merge(self):
        self.invoke(reviews.review, "--agent", "reader")

        def publish(pr, body, *, marker):
            if "action=signoff " in marker:
                return Outcome("uncertain", "inspect")
            return Forge.comment(self.api, pr, body, marker=marker)

        with patch.object(self.api, "comment", side_effect=publish):
            result = self.invoke(reviews.approve, "--agent", "reader")
        self.assertIn("Signoff publication failed", result["warning"])
        self.assertNotIn("AOS signoff confirmed", result["advice"])
        self.assertNotIn("pr merge", result["next"])

    def test_verdict_survives_long_broker_output(self):
        from aos.core.output import render

        for route, approved in (("pr.approve", True), ("pr.request-changes", False)):
            value = {
                "pr": 3,
                "reviewed": self.first,
                "head": self.first,
                "url": "link/2",
                "publication": "comment",
                "signoff": approved,
                "tests": {"published": list(range(80)), "warnings": ["keep this"]},
                "next": "aos pr reviews 3",
            }
            original = repr(value)
            output = render(route, value)
            tail = "\n".join(output.splitlines()[-10:])
            self.assertIn("reviewed: " + self.first, tail)
            self.assertIn("url: link/2", tail)
            self.assertIn("signoff: " + ("yes" if approved else "no"), tail)
            self.assertIn("keep this", output)
            self.assertEqual(original, repr(value))

    def test_parallel_shared_readers_count_once_per_alias(self):
        self.rules["regular"] = 2
        for name in ("a", "a", "b"):
            brief = self.invoke(reviews.review, "--agent", name)
            self.assertEqual("passed", brief["tests"]["unit"])
            verdict = self.invoke(reviews.approve, "--agent", name)
            self.assertEqual(verdict["signoff"], name == "b")
            self.assertEqual("comment", verdict["publication"])
        self.assertEqual(1, len(verdict["rounds"]))
        self.assertEqual(
            "signoff", self.invoke(reviews.reviews)["history"][-1]["action"]
        )
        self.assertFalse(verdict["native_approvals"])
        self.api.complete = False
        self.assertFalse(self.invoke(reviews.reviews)["signoff"])

    def test_late_verdict_native_review_and_resubmission(self):
        self.api.account = "other"
        self.invoke(reviews.review, "--agent", "reader")
        self.add("second", "author")
        late = self.invoke(reviews.approve, "--agent", "reader")
        self.assertEqual(self.first, late["reviewed"])
        self.assertFalse(late["signoff"])
        brief = self.invoke(reviews.review, "--agent", "reader")
        self.assertEqual("delta", brief["scope"])
        self.assertIn("second", brief["diff"])
        self.assertEqual(brief["diff"], self.invoke(diff.diff, "--round", "2")["diff"])
        approved = self.invoke(reviews.approve, "--agent", "reader")
        self.assertTrue(approved["native_approvals"])
        self.assertTrue(approved["signoff"])
        self.assertIsNone(approved["advice"])
        self.assertIn(f"aos pr merge 3 --head {self.api.pr.head}", approved["next"])

    def test_interleaved_corrections_and_one_peer(self):
        self.invoke(reviews.review, "--agent", "reader")
        first = self.add("typo", "reader")
        self.add("unrelated", "author")
        second = self.add("behavior", "reader")
        result = self.invoke(
            reviews.approve, "--agent", "reader", "--correction", "behavioral"
        )
        self.assertFalse(result["signoff"])
        self.assertEqual([first, second], [r["commit"] for r in result["corrections"]])
        self.invoke(reviews.approve, "--agent", "peer", "--commit", second[:10])
        patches = self.invoke(diff.diff, "--reviewer-changes")["corrections"]
        self.assertEqual([[], ["peer"]], [r["peers"] for r in patches])
        self.assertNotIn("unrelated", str(patches))

    def test_minor_self_correction(self):
        self.invoke(reviews.review, "--agent", "reader")
        fix = self.add("typo", "reader")
        verdict = self.invoke(
            reviews.approve, "--agent", "reader", "--correction", "minor"
        )
        self.assertEqual(fix, verdict["reviewed"])
        self.assertTrue(verdict["signoff"])
        self.assertTrue(verdict["corrections"][0]["self_approved"])
        self.assertNotIn("recommend", verdict["corrections"][0])

    def test_fresh_security_after_ordinary(self):
        self.rules["security"] = 1
        for name in ("author", "fresh"):
            self.invoke(reviews.review, "--agent", name)
            verdict = self.invoke(reviews.approve, "--agent", name)
            if name == "author":
                self.assertFalse(verdict["signoff"])
                self.assertEqual({"security": 1}, verdict["openings"])
        self.assertTrue(verdict["signoff"])

    def test_editing_old_approval_cannot_clear_newer_finding(self):
        self.invoke(reviews.review, "--agent", "reader")
        self.invoke(reviews.approve, "--agent", "reader")
        posts = self.api.posts
        old = posts[1]
        path = self.root / "findings"
        path.write_text("New blocker")
        self.invoke(
            reviews.request_changes, "--agent", "reader", "--body-file", str(path)
        )
        posts[1] = replace(old, created=old.updated, updated="9999")
        result = self.invoke(reviews.reviews)
        self.assertTrue(result["findings"])
        self.assertFalse(result["signoff"])

    def mark_ready(self):
        marker = f"<!-- aos v2 action=ready head={self.api.pr.head} base={self.api.pr.base} -->"
        self.api.comment(self.api.pr, marker, marker=marker)

    def test_prior_findings_survive_until_reviewed_again(self):
        self.invoke(reviews.review, "--agent", "reader")
        path = self.root / "findings"
        path.write_text("Handle empty input")
        result = self.invoke(
            reviews.request_changes, "--agent", "reader", "--body-file", str(path)
        )
        self.assertTrue(result["findings"])
        self.mark_ready()
        self.assertFalse(self.invoke(reviews.reviews)["rechecks"])
        self.add("fix", "author")
        self.assertFalse(self.invoke(reviews.reviews)["rechecks"])
        self.mark_ready()
        state = self.invoke(reviews.reviews)
        self.assertFalse(state["signoff"])
        self.assertIn("--kind regular --agent reader", state["rechecks"][0]["next"])
        brief = self.invoke(reviews.review, "--agent", "reader")
        self.assertEqual(result["findings"], brief["findings"])
        self.assertTrue(self.invoke(reviews.approve, "--agent", "reader")["signoff"])

    def test_no_current_diff_for_missing_history(self):
        self.api.pr.head = "a" * 40
        self.invoke(reviews.review, "--agent", "reader")
        self.api.pr.head = self.first
        with self.assertRaisesRegex(click.ClickException, "Missing historical"):
            self.invoke(diff.diff, "--round", "1")

    def test_no_unpinned_approval(self):
        with self.assertRaisesRegex(click.ClickException, "Review revision unknown"):
            self.invoke(reviews.approve, "--agent", "reader")
        self.assertFalse(self.api.posts)

    def test_cold_finding_keeps_follow_up_separate(self):
        self.rules = {"security": 1}
        self.invoke(reviews.review, "--agent", "cold")
        path = self.root / "finding"
        path.write_text("Reject malformed input")
        self.invoke(
            reviews.request_changes, "--agent", "cold", "--body-file", str(path)
        )
        self.add("narrow", "author")
        self.mark_ready()
        self.assertIn(
            "--follow-up", self.invoke(reviews.reviews)["rechecks"][0]["next"]
        )
        brief = self.invoke(reviews.review, "--agent", "cold", "--follow-up")
        self.assertEqual("delta", brief["scope"])
        verdict = self.invoke(reviews.approve, "--agent", "cold")
        self.assertTrue(verdict["signoff"])
        self.assertEqual(
            ["cold", "follow-up"],
            [r["phase"] for r in verdict["history"] if r["action"] == "verdict"],
        )

    def test_repeat_observed_writes_and_recover_signoff(self):
        for _ in range(2):
            self.invoke(reviews.review, "--agent", "reader")
            with patch.object(self.api, "viewer", return_value="shared") as viewer:
                self.invoke(reviews.approve, "--agent", "reader")
            viewer.assert_called_once_with()
        self.assertEqual(3, len(self.api.posts))
        self.invoke(reviews.approve, "--agent", "reader", "--new")
        self.assertEqual(4, len(self.api.posts))

    def test_contributor_cannot_fill_independent_opening(self):
        self.rules = {"independent": 1}
        self.invoke(reviews.review, "--agent", "author")
        verdict = self.invoke(reviews.approve, "--agent", "author")
        self.assertFalse(verdict["signoff"])
        self.assertFalse(verdict["corrections"])

    def test_thread_hint_requires_selection_and_template(self):
        def hinted(person):
            return dict(person, runtime="t3", model="sonnet", modelSource="thread")

        with patch.object(reviews, "public_actor", side_effect=hinted):
            with patch.object(
                reviews,
                "trusted",
                return_value={
                    "signatures": {"footer": "{RUNTIME} {MODEL}", "tagFields": []}
                },
            ):
                self.invoke(reviews.review, "--agent", "reader")
            with patch.object(
                reviews,
                "trusted",
                return_value={"signatures": {"footer": "{AGENT_SHORT}"}},
            ):
                self.invoke(reviews.approve, "--agent", "reader")
        first = self.api.posts[0].body
        self.assertNotIn("sonnet", first)
        self.assertTrue(first.endswith("- -"))
        self.assertNotIn("modelSource", first)
        second = self.api.posts[1].body
        self.assertIn("modelSource=thread", second)
        self.assertNotIn("(thread setting)", second)

    def test_disclosure_and_backfill(self):
        config = {
            "testBroker": {"enabled": True},
            "signatures": {"footer": "", "contributors": False, "tagFields": []},
        }
        with (
            patch.object(reviews, "trusted", return_value=config),
            patch(
                "aos.plugins.scoped.broker.backfill", return_value={"published": []}
            ) as publish,
        ):
            self.invoke(reviews.review, "--agent", "reader")
            self.invoke(reviews.approve, "--agent", "reader")
            publish.assert_called_once_with(self.api, self.api.pr)
        for item in self.api.posts:
            self.assertNotIn("contributors=", item.body)
            self.assertNotIn("model=", item.body)
            self.assertNotIn("From ", item.body)

    def test_ambiguous_start_needs_revision(self):
        self.invoke(reviews.review, "--agent", "unknown")
        self.add("newer", "author")
        self.invoke(reviews.review, "--agent", "unknown")
        with self.assertRaisesRegex(click.ClickException, "Review revision unknown"):
            self.invoke(reviews.approve, "--agent", "unknown")
        result = self.invoke(
            reviews.approve, "--agent", "unknown", "--head", self.first
        )
        self.assertFalse(result["signoff"])

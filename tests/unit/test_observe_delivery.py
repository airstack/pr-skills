"""Verify trace facade calls are delivered from scoped delivery modules.

Tests mock the trace facade to avoid requiring a live store. Each test
exercises one observable point and asserts the expected call was made.
No forge writes, no live harness, no network.
"""

import io
import unittest
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from aos.forge import Collection
from aos.forge.facts import Comment, Issue, Outcome, Pull, Repository

REPO = Repository("example.org", "repo", "org/project", "main")
PR = Pull(
    REPO,
    203,
    "https://example.org/pr/203",
    "Change title",
    "",
    "open",
    "author",
    "",
    (),
    "node",
    "topic",
    "repo",
    "a" * 40,
    "main",
    "b" * 40,
    False,
    None,
    None,
    1,
)


def _outcome(state="observed", identity="sha"):
    return Outcome(state, "inspect-url", identity)


def _issue(n):
    return Issue(REPO, n, f"url/{n}", "Title", "", "open", "author", "", ())


class FakeForge:
    def __init__(self):
        self.repository = REPO
        self.posts = []
        self.native = []
        self._viewer = "viewer"

    def pull(self, number):
        return PR

    def reviews(self, number):
        return Collection(tuple(self.native), True)

    def comments(self, number):
        return Collection(tuple(self.posts), True)

    def viewer(self):
        return self._viewer

    def issue(self, number):
        return _issue(number)

    def comment(self, pr, body, *, marker):
        item = Comment(
            len(self.posts) + 1, self._viewer, f"url/{len(self.posts)}", body, None
        )
        self.posts.append(item)
        return _outcome(identity=item.url)

    def review(self, pr, event, body, *, marker):
        item = Comment(
            len(self.posts) + 1, self._viewer, f"url/{len(self.posts)}", body, None
        )
        self.posts.append(item)
        return _outcome(identity=item.url)

    def closing_links(self, pr):
        return Collection((), True)

    def ready(self, pr):
        return _outcome()

    def merge(self, pr, *, method):
        return _outcome()


class TestPublicationOverlap(unittest.TestCase):
    def test_draft_lookup_overlaps_write_but_rechecks_head(self):
        from aos.plugins.scoped import workflow

        barrier = Barrier(2, timeout=5)
        api = FakeForge()
        draft = replace(PR, draft=True)

        def publish(config, action):
            barrier.wait()
            return {"signature": "Public signature"}

        def mark_ready(pr):
            barrier.wait()
            return _outcome()

        api.ready = mark_ready
        for current in (PR, replace(PR, head="d" * 40)):
            api.posts.clear()
            with (
                patch.object(workflow, "forge", return_value=api),
                patch.object(workflow, "checkout"),
                patch.object(workflow, "trusted", return_value={}),
                patch.object(workflow, "publisher", side_effect=publish),
                patch.object(workflow, "brief", return_value={"warnings": []}),
                patch.object(api, "pull", side_effect=[draft, current]),
            ):
                result = workflow.ready.callback(PR.number, False)
            if current == PR:
                self.assertTrue(api.posts[0].body.endswith("Public signature"))
            else:
                self.assertEqual(result["state"], "changed during publication")
                self.assertEqual(api.posts, [])

    def test_comments_overlap_one_hosted_read_and_preserve_gap(self):
        from aos.forge import ForgeError
        from aos.plugins.scoped import workflow

        api = FakeForge()
        barrier = Barrier(2, timeout=5)

        def comments(number):
            barrier.wait()
            return Collection((), True)

        def hosted(client, head, target):
            barrier.wait()
            raise ForgeError("unavailable")

        api.comments = comments
        with (
            patch.object(workflow.rules, "observe", side_effect=hosted) as observe,
            patch.object(workflow, "issue_summary", return_value={"warnings": []}),
            patch.object(
                workflow,
                "review_summary",
                return_value={
                    "policy": {"decisions": [], "warnings": [], "final": {}},
                    "findings": [],
                    "openings": ["regular"],
                    "active": [],
                    "approved": {},
                    "signoff": False,
                    "attribution": "unknown",
                    "complete": True,
                },
            ),
        ):
            result = workflow.brief(api, PR)
        observe.assert_called_once_with(api, PR.head, PR.target)
        self.assertIn("Hosted checks unavailable", result["tests"])


class TestBriefWork(unittest.TestCase):
    """brief() records PR work via trace.work."""

    def test_brief_records_pr(self):
        from aos.plugins.scoped import workflow

        api = FakeForge()
        with (
            patch.object(workflow.trace, "work") as mock_work,
            patch("aos.plugins.scoped.workflow.policy_hooks.hooks", return_value=()),
            patch(
                "aos.plugins.scoped.workflow.landing.intent",
                return_value={"repo": "org/project", "pr": 203, "method": "squash"},
            ),
            patch(
                "aos.plugins.scoped.workflow.landing.command",
                return_value="aos pr merge 203",
            ),
            patch(
                "aos.plugins.scoped.workflow.evidence.summary",
                return_value={"state": "unknown", "detail": [], "suites": []},
            ),
            patch(
                "aos.plugins.scoped.workflow.review_summary",
                return_value={
                    "openings": {},
                    "active": [],
                    "findings": [],
                    "rechecks": [],
                    "approved": {},
                    "signoff": False,
                    "attribution": "declared",
                    "complete": True,
                    "policy": {"decisions": [], "warnings": [], "final": {}},
                    "history": [],
                    "rounds": [],
                    "corrections": [],
                    "native_approvals": [],
                    "requirements": {},
                },
            ),
            patch(
                "aos.plugins.scoped.workflow.issue_summary",
                return_value={
                    "title": "Change title",
                    "target": "main",
                    "default_target": True,
                    "refs": [],
                    "closes": [],
                    "intent_known": True,
                    "closing_links": [],
                    "links_complete": True,
                    "issue_states": {},
                    "followups": [],
                    "warnings": [],
                },
            ),
        ):
            workflow.brief(api, PR)
        mock_work.assert_called_with("pr", 203, observed=True)


class TestVerdictEvent(unittest.TestCase):
    """_verdict() records a trace event after publishing."""

    def test_verdict_emits_event(self):
        from aos.plugins.scoped import reviews

        api = FakeForge()
        pr = replace(
            PR,
            head="b" * 40,
            base="a" * 40,
            author="other",
        )
        api.pull = lambda n: pr

        fake_history = [
            {
                "action": "round-start",
                "coverage": "declared",
                "agent": "reviewer-1",
                "head": "b" * 40,
                "base": "a" * 40,
                "kind": "regular",
                "phase": "peer",
                "scope": "full",
                "result": None,
                "url": "url/1",
                "author": "viewer",
                "native": False,
                "digest": "d",
            }
        ]

        with (
            patch.object(reviews.trace, "event") as mock_event,
            patch.object(reviews.trace, "work"),
            patch("aos.plugins.scoped.reviews.forge", return_value=api),
            patch(
                "aos.plugins.scoped.reviews.checkout",
                return_value=SimpleNamespace(root=None),
            ),
            patch(
                "aos.plugins.scoped.reviews.actor",
                return_value={
                    "agent": "reviewer-1",
                    "skill": "pr-reviewer",
                    "machine": None,
                    "modelSource": "config",
                },
            ),
            patch("aos.plugins.scoped.reviews.current_account", return_value=False),
            patch("aos.plugins.scoped.reviews.trusted", return_value=None),
            patch(
                "aos.plugins.scoped.reviews.review_summary",
                return_value={
                    "openings": {},
                    "active": [],
                    "findings": {},
                    "rechecks": [],
                    "approved": {"regular": set()},
                    "signoff": False,
                    "attribution": "declared",
                    "complete": True,
                    "history": fake_history,
                    "policy": {"decisions": [], "warnings": [], "final": {}},
                    "requirements": {"regular": 1},
                    "rounds": [],
                    "corrections": [],
                    "native_approvals": [],
                },
            ),
            patch("aos.plugins.scoped.reviews.commits", return_value=[]),
            patch("aos.plugins.scoped.reviews.delta", return_value=None),
            patch("aos.plugins.scoped.reviews.tag_fields", return_value=""),
        ):
            reviews._verdict(
                number=203,
                agent="reviewer-1",
                kind=("regular",),
                head="b" * 40,
                body_file=io.StringIO("findings text"),
                result="blocked",
                new=False,
            )

        verdict_calls = [c for c in mock_event.call_args_list if "pr.verdict" in c.args]
        self.assertTrue(
            any(c.kwargs.get("result") == "blocked" for c in verdict_calls),
            f"Expected pr.verdict blocked; got {mock_event.call_args_list}",
        )


class TestPolicyRequirementsEvent(unittest.TestCase):
    """_describe() emits a policy.requirements event."""

    def test_requirements_event_emitted(self):
        import tempfile
        from pathlib import Path

        from aos.plugins.scoped import policy

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class FakeAPI:
                client = SimpleNamespace(root=root)
                repository = REPO

                def paths(self, pr):
                    return Collection(["app/main.py"], True)

                def issue(self, n):
                    raise AssertionError("no issue")

            fake_pr = replace(PR, base="a" * 40, head="b" * 40, body="")

            with (
                patch.object(policy.trace, "event") as mock_event,
                patch("aos.plugins.scoped.policy.trusted", return_value=None),
                patch("aos.plugins.scoped.policy._have", return_value=False),
                patch("aos.plugins.scoped.policy_hooks.hooks", return_value=()),
                patch("aos.plugins.scoped.policy_hooks.digest", return_value=""),
            ):
                state = policy._state(FakeAPI())
                policy._describe(FakeAPI(), fake_pr, state)

        req_calls = [
            c for c in mock_event.call_args_list if "policy.requirements" in c.args
        ]
        self.assertTrue(
            len(req_calls) >= 1,
            f"Expected policy.requirements event; got {mock_event.call_args_list}",
        )


class TestCarryDecisionEvent(unittest.TestCase):
    """carry_decision() emits a policy.carry event."""

    def test_carry_event_emitted(self):
        import tempfile
        from pathlib import Path

        from aos.plugins.scoped import policy

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class FakeAPI:
                client = SimpleNamespace(root=root)
                repository = REPO

                def paths(self, pr):
                    return Collection([], True)

            fake_pr = replace(PR, base="a" * 40, head="c" * 40, body="")

            with (
                patch.object(policy.trace, "event") as mock_event,
                patch("aos.plugins.scoped.policy.trusted", return_value=None),
                patch("aos.plugins.scoped.policy._have", return_value=False),
                patch("aos.plugins.scoped.policy_hooks.hooks", return_value=()),
                patch("aos.plugins.scoped.policy_hooks.digest", return_value=""),
                patch(
                    "aos.plugins.scoped.policy._builtin",
                    return_value=("unknown", "missing objects"),
                ),
            ):
                policy.carry_decision(FakeAPI(), fake_pr, "b" * 40, "regular")

        carry_calls = [c for c in mock_event.call_args_list if "policy.carry" in c.args]
        self.assertTrue(
            len(carry_calls) >= 1,
            f"Expected policy.carry event; got {mock_event.call_args_list}",
        )
        self.assertEqual(carry_calls[0].kwargs.get("action"), "unknown")


class TestHookExecEvent(unittest.TestCase):
    """policy_hooks.run() emits policy.hook.exec event on each return path."""

    def _make_entry(self):
        entry = MagicMock()
        entry.provider = "test-hook"
        entry.load.return_value = lambda ctx, proposal: {"require": {}}
        return entry

    def test_unavailable_emits_event(self):
        from aos.plugins.scoped import policy_hooks

        entry = self._make_entry()
        with (
            patch.object(policy_hooks.trace, "event") as mock_event,
            patch(
                "aos.plugins.scoped.policy_hooks.os.fork",
                side_effect=OSError("no fork"),
            ),
        ):
            _result, failure = policy_hooks.run(
                entry, policy_hooks.REQUIREMENTS, {}, {}, MagicMock(), timeout=1.0
            )
        self.assertEqual(failure, "unavailable")
        mock_event.assert_called_once_with(
            "policy.hook.exec", provider="test-hook", result="unavailable"
        )

    def test_ok_emits_event(self):
        from aos.plugins.scoped import policy_hooks

        entry = self._make_entry()
        reads = iter([b'{"result": null}', b""])
        with (
            patch.object(policy_hooks.trace, "event") as mock_event,
            patch("aos.plugins.scoped.policy_hooks.os.fork", return_value=1),
            patch("aos.plugins.scoped.policy_hooks.os.close"),
            patch("aos.plugins.scoped.policy_hooks.os.kill"),
            patch(
                "aos.plugins.scoped.policy_hooks.os.read",
                side_effect=reads,
            ),
            patch(
                "aos.plugins.scoped.policy_hooks.select.select",
                return_value=([True], [], []),
            ),
            patch(
                "aos.plugins.scoped.policy_hooks.os.waitpid",
                return_value=(1, 0),
            ),
            patch("aos.plugins.scoped.policy_hooks.os.WIFEXITED", return_value=True),
            patch("aos.plugins.scoped.policy_hooks.os.WEXITSTATUS", return_value=0),
        ):
            _result, failure = policy_hooks.run(
                entry, policy_hooks.REQUIREMENTS, {}, {}, MagicMock(), timeout=1.0
            )
        self.assertIsNone(failure)
        mock_event.assert_called_once_with(
            "policy.hook.exec", provider="test-hook", result="ok"
        )


class TestIssueWork(unittest.TestCase):
    """issues.py records issue/PR work links."""

    def test_pr_issues_records_pr(self):
        from aos.plugins.scoped import issues

        api = FakeForge()
        with (
            patch.object(issues.trace, "work") as mock_work,
            patch("aos.plugins.scoped.issues.forge", return_value=api),
        ):
            issues.pr_issues.callback(number=203)
        mock_work.assert_called_with("pr", 203, observed=True)

    def test_issue_view_records_issue(self):
        from aos.plugins.scoped import issues

        api = FakeForge()
        with (
            patch.object(issues.trace, "work") as mock_work,
            patch("aos.plugins.scoped.issues.forge", return_value=api),
        ):
            issues.issue_view.callback(number=42)
        mock_work.assert_called_with("issue", 42, observed=True)


class TestReviewHistoryWork(unittest.TestCase):
    """review_summary records the PR as observed."""

    def test_records_pr_observed(self):
        from aos.plugins.scoped import review_history

        api = FakeForge()
        pr = replace(PR, base="a" * 40, head="b" * 40)

        with (
            patch.object(review_history.trace, "work") as mock_work,
            patch("aos.plugins.scoped.policy.carry", return_value=True),
            patch(
                "aos.plugins.scoped.policy.describe",
                return_value={
                    "requirements": {},
                    "final": {},
                    "decisions": [],
                    "warnings": [],
                    "uncertain": False,
                    "details": {},
                },
            ),
            patch("aos.plugins.scoped.review_history.commits", return_value=[]),
        ):
            review_history.review_summary(
                api,
                pr,
                [],
                reviews=Collection((), True),
            )

        mock_work.assert_called_with("pr", 203, observed=True)


class TestSubmitContextPropagation(unittest.TestCase):
    """trace.submit is used for ThreadPoolExecutor submissions."""

    def test_issue_states_uses_trace_submit(self):
        """_issue_states uses trace.submit when pool.map would run."""
        from aos.plugins.scoped import issues

        api = FakeForge()
        submitted = []

        def fake_submit(executor, fn, *args, **kwargs):
            submitted.append((fn, args))
            return executor.submit(fn, *args, **kwargs)

        with patch.object(issues.trace, "submit", side_effect=fake_submit):
            result = issues._issue_states(api, [1, 2, 3], prefetched=False)

        self.assertEqual(
            len(submitted), 3, "Expected 3 trace.submit calls for 3 issues"
        )
        # FakeForge.issue() returns open issues, so states are "open" not "unknown"
        self.assertEqual(len(result), 3)

    def test_brief_uses_trace_submit(self):
        """brief() passes pool submissions through trace.submit."""
        from aos.plugins.scoped import workflow

        api = FakeForge()
        submitted = []

        def fake_submit(executor, fn, *args, **kwargs):
            submitted.append(fn)
            return executor.submit(fn, *args, **kwargs)

        with (
            patch.object(workflow.trace, "submit", side_effect=fake_submit),
            patch.object(workflow.trace, "work"),
            patch("aos.plugins.scoped.workflow.policy_hooks.hooks", return_value=()),
            patch(
                "aos.plugins.scoped.workflow.landing.intent",
                return_value={"repo": "org/project", "pr": 203, "method": "squash"},
            ),
            patch(
                "aos.plugins.scoped.workflow.landing.command",
                return_value="aos pr merge 203",
            ),
            patch(
                "aos.plugins.scoped.workflow.evidence.summary",
                return_value={"state": "unknown", "detail": [], "suites": []},
            ),
            patch(
                "aos.plugins.scoped.workflow.review_summary",
                return_value={
                    "openings": {},
                    "active": [],
                    "findings": [],
                    "rechecks": [],
                    "approved": {},
                    "signoff": False,
                    "attribution": "declared",
                    "complete": True,
                    "policy": {"decisions": [], "warnings": [], "final": {}},
                    "history": [],
                    "rounds": [],
                    "corrections": [],
                    "native_approvals": [],
                    "requirements": {},
                },
            ),
            patch(
                "aos.plugins.scoped.workflow.issue_summary",
                return_value={
                    "title": "Change title",
                    "target": "main",
                    "default_target": True,
                    "refs": [],
                    "closes": [],
                    "intent_known": True,
                    "closing_links": [],
                    "links_complete": True,
                    "issue_states": {},
                    "followups": [],
                    "warnings": [],
                },
            ),
        ):
            workflow.brief(api, PR)

        self.assertGreater(len(submitted), 0, "brief() must use trace.submit")


if __name__ == "__main__":
    unittest.main()

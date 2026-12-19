"""Exercise standalone issue work without network or fleet state."""

import unittest
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

import click
from click.testing import CliRunner

from aos.forge import Collection, ForgeError, GitHub
from aos.forge.facts import Comment, Issue, Link, Outcome, Pull, Repository
from aos.plugins.scoped import issues
from aos.plugins.scoped.runtime import compose

REPO = Repository("example.org", "repo", "org/project", "main")
PR = Pull(
    REPO,
    203,
    "url",
    "Change",
    "Manual prose",
    "open",
    "owner",
    "",
    (),
    "node",
    "topic",
    "repo",
    "a" * 40,
    "main",
    "b" * 40,
    True,
    None,
    None,
    1,
)


def issue(n):
    return Issue(
        REPO, n, f"issue/{n}", "Fix", "Requirements", "open", "owner", "", ("ui",)
    )


class ScopedIssues(unittest.TestCase):
    def setUp(self):
        self.api = Mock(spec=GitHub)
        self.api.repository = REPO
        self.api.issue.side_effect = issue
        self.api.pull.return_value = PR
        self.api.pulls.return_value = Collection((PR,), True)
        self.api.closing_links.return_value = Collection((), True)
        self.enterContext(patch.object(issues, "forge", return_value=self.api))

    def test_move_and_ambiguity_preserve_unrelated_text(self):
        prefix = "Closes #42 (manually)\r\n"
        body, _ = issues._edit(prefix, (1,), (2, 3))
        body += "\n\nFooter"
        changed, warnings = issues._edit(body, (2,), (1, 2))
        self.assertEqual(len(warnings), 1)
        self.assertEqual(issues._intent(changed)[1:], ({2}, {1, 3}))
        self.assertTrue(changed.startswith(prefix))
        self.assertTrue(changed.endswith("\n\nFooter"))
        self.assertEqual(issues._edit(changed, (2,), (1,))[0], changed)
        with self.assertRaises(click.ClickException):
            issues._edit(changed.replace("Refs #2", "Keep this"), (2,), ())

    def test_link_rechecks_and_reuses(self):
        body, _ = issues._edit(PR.body, (102,), (101,))
        updated = replace(PR, body=body)
        self.api.pull.side_effect = [PR, updated, updated]
        self.api.update_body.return_value = Outcome("observed", "inspect", "url")
        for _ in range(2):
            result = issues.link_issues.callback(203, (102,), (101,), False)
            self.assertEqual(result["refs"], [102])
            self.assertEqual(result["closes"], [101])
        self.api.update_body.assert_called_once_with(PR, body)

    def test_merge_partial_data_and_unexpected_links(self):
        body, _ = issues._edit("", (105,), (101, 102))
        pr = replace(PR, body=body, merged_at="now", target="stack")
        self.api.closing_links.return_value = Collection(
            (
                Link("repo", 105, "url", "Background", "open"),
                Link("other", 101, "external", "Other", "closed"),
                Link("repo", 102, "url", "Done", "closed"),
            ),
            False,
        )
        self.api.issue.side_effect = ForgeError("unavailable")
        result = issues.issue_summary(self.api, pr)
        self.assertEqual(result["followups"], [101])
        self.assertEqual(
            result["issue_states"], {"105": "open", "101": "unknown", "102": "closed"}
        )
        self.assertFalse(result["links_complete"])
        self.assertFalse(result["default_target"])
        self.assertIn("#105 is open after merge", str(result["warnings"]))
        self.assertIn("external", str(result["warnings"]))

    @patch.object(issues, "_publish")
    @patch.object(
        issues, "_git", side_effect=["topic", PR.head, "Change", "topic", PR.head]
    )
    def test_open_then_reuse_draft(self, git, publish):
        body, _ = issues._edit("", (105,), (101, 102))
        opened = Collection((replace(PR, body=body),), True)
        self.api.pulls.side_effect = [Collection((), True), opened, opened]
        self.api.create_pull.return_value = Outcome("observed", "inspect", "url")
        for reused in (False, True):
            result = issues.create.callback(None, "", None, (105,), (101, 102), False)
            self.assertEqual(result["reused"], reused)
            self.assertEqual(result["next"], "aos pr ready 203")
        self.api.create_pull.assert_called_once_with(
            "Change", body, branch="topic", head=PR.head, target="main"
        )
        publish.assert_called_once_with("topic", PR.head, REPO, creating=True)
        self.api.update_body.assert_not_called()

    @patch.object(issues, "_publish")
    @patch.object(issues, "_git", side_effect=["topic", PR.head, "Change"])
    def test_create_uses_receipt_without_second_scan(self, git, publish):
        self.api.pulls.return_value = Collection((), True)
        self.api.create_pull.return_value = Outcome(
            "observed", "inspect", PR.url, pull=PR
        )
        result = issues.create.callback(None, "", None, (), (), False)
        self.assertEqual(result["head"], PR.head)
        self.api.pulls.assert_called_once_with()
        self.api.closing_links.assert_called_once_with(PR)

    def test_unlinked_issue_states_overlap_and_keep_order(self):
        started = Barrier(2, timeout=5)

        def read(number):
            started.wait()
            if number == 2:
                raise ForgeError("offline")
            return issue(number)

        self.api.issue.side_effect = read
        body, _ = issues._edit("", (1, 2), ())
        result = issues.issue_summary(self.api, replace(PR, body=body))
        self.assertEqual(
            list(result["issue_states"].items()), [("1", "open"), ("2", "unknown")]
        )
        self.assertEqual(result["warnings"], ["State of #2 unknown."])

    @patch.object(issues, "checkout")
    @patch.object(issues, "current_account", return_value=True)
    @patch.object(issues.accounts, "environment")
    @patch.object(issues, "_git")
    def test_create_push_preserves_diverged_branch(self, git, env, current, root):
        git.side_effect = [
            "git@example.org:org/project.git",
            "https://example.org/org/project",
            click.ClickException("rejected"),
            "c" * 40 + "\trefs/heads/topic",
        ]
        with self.assertRaisesRegex(click.ClickException, "Origin already has") as ctx:
            issues._publish("topic", PR.head, REPO, creating=True)
        self.assertIn(f"aos git switch -c aos-work-{PR.head[:12]}", str(ctx.exception))
        self.assertIn("aos git ls-remote origin refs/heads/topic", str(ctx.exception))
        self.assertEqual(
            [call.args[0] for call in git.call_args_list],
            ["remote", "remote", "push", "ls-remote"],
        )
        self.assertEqual(
            git.call_args_list[2].args,
            ("push", "--no-follow-tags", "origin", PR.head + ":refs/heads/topic"),
        )

    @patch.object(issues, "checkout")
    @patch.object(issues, "current_account", return_value=True)
    @patch.object(issues.accounts, "environment")
    @patch.object(issues, "_git")
    def test_push_rechecks_after_failure_without_retry(self, git, env, current, root):
        git.side_effect = [
            "git@example.org:org/project.git",
            "https://example.org/org/project",
            "",
            click.ClickException("lost response"),
            PR.head + "\trefs/heads/topic",
        ]
        issues._publish("topic", PR.head, REPO)
        env.assert_called_once_with(
            root.return_value, "git", current=True, host=REPO.host
        )
        self.assertEqual(
            [call.args[0] for call in git.call_args_list],
            ["remote", "remote", "ls-remote", "push", "ls-remote"],
        )

    def test_batch_surfaces_overlap(self):
        body, _ = issues._edit("", (), (101,))
        self.api.pulls.return_value = Collection((replace(PR, body=body),), True)
        result = issues.batch.callback((101, 102))
        self.assertEqual(result["issues"][0]["linked_prs"], [203])
        self.assertEqual(result["shared_labels"], ["ui"])
        self.assertEqual(result["next"], "aos issue claim 102")

    @patch.object(issues, "actor", return_value={"agent": "reader"})
    def test_claim_retry_and_deliberate_repeat(self, actor):
        self.enterContext(
            patch.object(issues, "checkout", return_value=Path("/consumer"))
        )
        self.enterContext(
            patch.object(
                issues.accounts,
                "trusted",
                return_value={"signatures": {"footer": "signed"}},
            )
        )
        self.api.viewer.return_value = "owner"
        self.api.comments.return_value = Collection((), True)
        self.api.comment.return_value = Outcome("observed", "inspect", "comment")
        result = issues.issue_claim.callback((101, 101), False)
        self.assertEqual(result["claims"][0]["body"], "Requirements")
        body = self.api.comment.call_args.args[1]
        self.assertTrue(body.endswith("\n\nsigned"))
        body = body.removesuffix("\n\nsigned")
        self.api.comments.return_value = Collection(
            (Comment(1, "owner", "comment", body, None),), True
        )
        issues.issue_claim.callback((101,), False)
        self.api.comment.assert_called_once()
        issues.issue_claim.callback((101,), True)
        self.assertEqual(self.api.comment.call_count, 2)

    @patch.object(issues, "_git")
    def test_wrong_push_destination_fails_before_publication(self, git):
        git.side_effect = [
            "https://example.org/org/project",
            "git@example.org:org/other.git",
        ]
        with self.assertRaisesRegex(click.ClickException, "does not match"):
            issues._publish("topic", PR.head, REPO)
        self.assertEqual(git.call_count, 2)

    def test_uncertain_write_reports_inspection_without_second_attempt(self):
        self.api.update_body.return_value = Outcome("uncertain", "inspect-destination")
        with self.assertRaisesRegex(click.ClickException, "inspect-destination"):
            issues.link_issues.callback(203, (101,), (), False)
        self.api.update_body.assert_called_once()

    @patch.object(issues, "_git")
    def test_dry_run_multivalue_does_not_publish(self, git):
        cmd = compose(Path("/consumer"), issues.ACTIONS, loader=lambda *_: None)
        result = CliRunner().invoke(
            cmd,
            ["pr", "create", "--closes", "101", "102", "--refs", "105", "--dry-run"],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, 0, result.output)
        git.assert_not_called()
        self.api.create_pull.assert_not_called()

    def test_click_moves_several_issues_without_removing_manual_links(self):
        cmd = compose(Path("/consumer"), issues.ACTIONS, loader=lambda *_: None)
        self.api.update_body.return_value = Outcome("observed", "inspect", "url")
        result = CliRunner().invoke(
            cmd,
            [
                "pr",
                "link-issues",
                "203",
                "--closes",
                "101",
                "102",
                "--refs",
                "105",
                "--json",
            ],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, 0, result.output)
        body = self.api.update_body.call_args.args[1]
        self.assertTrue(body.startswith(PR.body))
        self.assertEqual(issues._intent(body)[1:], ({105}, {101, 102}))

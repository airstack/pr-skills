import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

from aos.forge import Client, ForgeError, GitHub
from aos.forge.transport import DiffTooLarge

REPO = {"node_id": "repo-id", "full_name": "a/b", "default_branch": "main"}
USER = {"login": "me"}
ISSUE = {
    "number": 2,
    "html_url": "url",
    "title": "Fix",
    "body": "marker",
    "user": USER,
    "state": "open",
    "labels": [{"name": "test"}],
    "updated_at": "then",
}
PR = {
    **ISSUE,
    "node_id": "pr-id",
    "head": {"sha": "h", "repo": REPO, "ref": "feature"},
    "base": {"sha": "b", "ref": "main"},
    "draft": True,
    "merged_at": None,
    "changed_files": 1,
}
COMMENT = {**ISSUE, "id": 5, "html_url": "comment"}
LINK = {
    "repository": {"id": "rid"},
    "url": "issue",
    "number": 5,
    "state": "OPEN",
    "title": "Issue",
}


class Forge(unittest.TestCase):
    def test_only_explicit_oversized_pr_diff_is_recoverable(self):
        client = Client(Path("."), "github.com", "a/b")
        client._env = {}
        body = (
            b'{"errors":[{"resource":"PullRequest","field":"diff","code":"too_large"}]}'
        )
        for status, path, raw, expected in (
            (406, "pulls/2", body, DiffTooLarge),
            (406, "pulls/2", body.replace(b"diff", b"body"), ForgeError),
            (406, "pulls/2", b"unavailable", ForgeError),
            (406, "issues/2", body, ForgeError),
            (403, "pulls/2", body, ForgeError),
        ):
            response = Mock(
                returncode=1, stdout=raw, stderr=f"gh: error (HTTP {status})".encode()
            )
            with (
                self.subTest(status=status, path=path, body=raw),
                patch("aos.forge.transport.subprocess.run", return_value=response),
                self.assertRaises(ForgeError) as error,
            ):
                client.request(
                    "diff", path, headers={"Accept": "application/vnd.github.diff"}
                )
            self.assertIs(type(error.exception), expected)

    def test_parallel_reads_share_account_but_not_request_lock(self):
        client = Client(Path("."), "github.com", "a/b")
        rendezvous = Barrier(4, timeout=5)

        def respond(*args, **kwargs):
            rendezvous.wait()
            return Mock(returncode=0, stdout=b"{}")

        with (
            patch("aos.native.accounts.environment", return_value={}) as env,
            patch("aos.forge.transport.subprocess.run", side_effect=respond),
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            results = list(
                pool.map(lambda _: client.request("read", "issues"), range(4))
            )
        self.assertEqual(results, [{}] * 4)
        env.assert_called_once()
        self.assertEqual(client.counts["user", "read"], 4)

    def make(self, *responses, **kwargs):
        self.send = Mock(side_effect=responses)
        self.client = Client(
            Path("."), "github.com", "a/b", transport=self.send, **kwargs
        )
        return GitHub(self.client)

    def test_summary_pagination_preserves_partial(self):
        api = self.make(
            [ISSUE] * 98 + [{"pull_request": {}}, {}],
            TimeoutError(),
            REPO,
            purpose="monitor",
        )
        rows = api.issues()
        self.assertFalse(rows.complete)
        self.assertEqual(len(rows.items), 98)
        self.assertEqual(rows.items[0].repository.id, "repo-id")
        self.assertEqual(
            self.client.counts, {("monitor", "issues"): 2, ("monitor", "repository"): 1}
        )
        self.assertIn("page=2", self.send.call_args_list[1].args[1])

    def test_rename_includes_original_path(self):
        api = self.make(
            PR, REPO, [{"filename": "docs/a", "previous_filename": "auth/a"}], PR
        )
        paths = api.paths(api.pull(2))
        self.assertTrue(paths.complete)
        self.assertEqual(paths.items, ("docs/a", "auth/a"))

    def test_link_cursor_and_diff(self):
        def page(more):
            return {
                "data": {
                    "node": {
                        "closingIssuesReferences": {
                            "nodes": [LINK],
                            "pageInfo": {"hasNextPage": more, "endCursor": "next"},
                        }
                    }
                }
            }

        api = self.make(
            PR,
            REPO,
            page(True),
            page(False),
            [{"filename": "a"}],
            PR,
            "diff",
            PR,
            dry_run=True,
        )
        pr = api.pull(2)
        links = api.closing_links(pr)
        self.assertTrue(links.complete)
        self.assertEqual(links.items[0].repository_id, "rid")
        self.assertEqual(
            self.send.call_args_list[3].args[2]["variables"]["after"], "next"
        )
        self.assertEqual(api.paths(pr).items, ("a",))
        self.assertEqual(api.diff(pr), "diff")
        self.assertEqual(self.client.counts["user", "links"], 2)

    def test_lost_replies(self):
        for author, state in [(USER, "observed"), ({"login": "another"}, "uncertain")]:
            api = self.make(
                ISSUE, REPO, TimeoutError(), USER, [{**COMMENT, "user": author}]
            )
            outcome = api.comment(api.issue(2), "marker", marker="marker")
            self.assertEqual(outcome.state, state)
            self.assertEqual(self.client.counts["write", "comment"], 1)
            self.assertIn("repos/a/b/issues/2/comments", outcome.inspection)

    def test_create_and_review_recovery(self):
        api = self.make(
            TimeoutError(),
            USER,
            [ISSUE],
            REPO,
            {"object": {"sha": "h"}},
            TimeoutError(),
            USER,
            [PR],
            PR,
            PR,
            TimeoutError(),
            USER,
            [{**COMMENT, "state": "APPROVED", "commit_id": "h"}],
        )
        self.assertEqual(
            api.create_issue("Fix", "marker", marker="marker").identity, "url"
        )
        self.assertEqual(
            api.create_pull(
                "Fix", "marker", branch="feature", head="h", target="main"
            ).identity,
            "url",
        )
        self.assertEqual(
            api.review(api.pull(2), "APPROVE", "marker", marker="marker").identity,
            "comment",
        )
        self.assertEqual(
            sum(n for (kind, _), n in self.client.counts.items() if kind == "write"), 3
        )

    def test_pull_uses_matching_base_metadata_only(self):
        for embedded in (REPO, None, {"node_id": "id"}, dict(REPO, full_name="fork/b")):
            row = dict(PR, base={**PR["base"], "repo": embedded})
            api = self.make(row, REPO)
            self.assertEqual(api.pull(2).repository.name, "a/b")
            self.assertEqual(api.repository.id, "repo-id")
            self.assertEqual(self.send.call_count, 1 if embedded == REPO else 2)

    def test_create_receipt_includes_observed_pull_or_only_url(self):
        for row in (PR, {"html_url": "url", "head": {"sha": "h"}}):
            api = self.make({"object": {"sha": "h"}}, row, REPO)
            result = api.create_pull(
                "Fix", "marker", branch="feature", head="h", target="main"
            )
            self.assertEqual(result.identity, "url")
            self.assertEqual(
                result.pull and result.pull.number, 2 if row is PR else None
            )
            self.assertEqual(self.client.counts["write", "create_pull"], 1)

    def test_ready_and_merge(self):
        ready = {**PR, "draft": False}
        landed = {
            **ready,
            "merged_at": "today",
            "merge_commit_sha": "landed",
            "state": "closed",
        }
        api = self.make(
            PR, REPO, PR, TimeoutError(), ready, ready, TimeoutError(), landed
        )
        pr = api.pull(2)
        self.assertEqual(api.ready(pr).state, "observed")
        self.assertEqual(api.merge(pr, method="squash").identity, "landed")
        self.assertEqual(self.send.call_args_list[-2].args[2]["sha"], "h")

    def test_reject_changed_body_and_dry_run(self):
        api = self.make(PR, REPO, {**PR, "body": "different"})
        self.assertEqual(api.update_body(api.pull(2), "new").state, "rejected")
        self.assertEqual(self.send.call_count, 3)
        api = self.make(dry_run=True)
        self.assertEqual(
            api.create_issue("title", "marker", marker="marker").state, "rejected"
        )
        self.send.assert_not_called()

    @patch("aos.native.accounts.environment", return_value={"key": "test"})
    @patch("aos.forge.transport.subprocess.run")
    def test_gh(self, run, env):
        client = Client(Path("."), "github.com", "a/b")
        run.return_value = Mock(returncode=0, stdout=b'{"ok":true}')
        self.assertEqual(
            client.request("read", "issues", headers={"If-None-Match": "etag"}),
            {"ok": True},
        )
        self.assertEqual(run.call_args.kwargs["env"], env.return_value)
        self.assertIn("If-None-Match: etag", run.call_args.args[0])
        run.return_value = Mock(returncode=1, stderr=b"gh: fail (HTTP 422)")
        with self.assertRaises(ForgeError) as raised:
            client.request("write", "issues", method="POST", data={"body": "private"})
        self.assertFalse(raised.exception.uncertain)
        self.assertNotIn("private", run.call_args.args[0])

    def test_edit_conflict_and_lost_reply(self):
        api = self.make(
            [COMMENT],
            {**COMMENT, "body": "other"},
            COMMENT,
            USER,
            TimeoutError(),
            {**COMMENT, "body": "edited"},
        )
        previous = api.comments(2).items[0]
        self.assertEqual(api.edit_comment(previous, "edited").state, "rejected")
        self.assertEqual(api.edit_comment(previous, "edited").state, "observed")
        self.assertEqual(self.client.counts["write", "edit_comment"], 1)

    def test_scoped_domain_does_not_speak_github(self):
        import ast
        import re

        root = Path(__file__).resolve().parents[2] / "aos" / "plugins" / "scoped"
        files = list(root.rglob("*.py"))
        self.assertTrue(files)
        github = re.compile(
            r"^(?:gh$|gh |/?repos/|/?graphql$|(?:pulls|issues|actions|commits|branches)/)|api\.github\.com|application/vnd\.github"
        )
        for file in files:
            for node in ast.walk(ast.parse(file.read_text())):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertIsNone(
                        github.search(node.value), f"{file}:{node.lineno}"
                    )
                    self.assertNotIn(
                        node.value,
                        {
                            "merge_commit_sha",
                            "closingIssuesReferences",
                            "headRefOid",
                            "html_url",
                            "check_runs",
                            "workflow_runs",
                            "pull_request_id",
                        },
                    )
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(
                        node.module, {"aos.forge.transport", "aos.forge.github"}
                    )

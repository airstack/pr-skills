"""Offline GitHub responses. Detached workers use a fixture gh executable."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime
from email.utils import formatdate
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs

from aos.adapters.github import UNCLEAR, Missing, containing, APIError, Rejected, unpack, marker, iso
from aos.core import claims, polling, sync, topics
from aos.core.store import Failure
from aos.host import poll, projects
from aos.host.cli import Host
from aos.sdk import Instance, Outcome
from tests.base import retry_fixture_writes
from tests.test_host import repo


class Replay:
    def __init__(self, path):
        self.path = path
        self.data = json.loads(
            Path(__file__).with_name("fixtures").joinpath("github.json").read_text()
        )
        # Run the recordings independently of the host clock.
        for row in [self.data["pr"], self.data["issue"], *self.data["comments"]]:
            row["updated_at"] = iso(time.time() - 15)
        for row in self.data["reviews"]:
            row["submitted_at"] = iso(time.time() - 14)
        self.calls = []
        self.refs = []
        self.conditional = False
        self.skew = None  # Seconds that GitHub's clock is ahead. None sends no Date header.
        self.save(self.data["comments"])

    def save(self, rows):
        self.path.write_text(json.dumps(rows))

    def rows(self):
        return json.loads(self.path.read_text())

    def review(self, data):
        """Apply GitHub's rule for the PR author to a submitted review."""
        author = (self.data["pr"].get("user") or {}).get("login", "").casefold()
        if author == "sample" and data["event"] != "COMMENT":
            raise Rejected("HTTP 422")
        number = 301 + len(self.data["reviews"])
        row = dict(
            self.data["reviews"][0], id=number, body=data["body"], commit_id=data["commit_id"],
            state={"COMMENT": "COMMENTED", "APPROVE": "APPROVED",
                   "REQUEST_CHANGES": "CHANGES_REQUESTED"}[data["event"]],
            submitted_at=iso(time.time()),
            html_url=f"https://example.invalid/pull/12#pullrequestreview-{number}",
        )
        self.data["reviews"].append(row)
        return row

    def __call__(self, url, method="GET", data=None, **kwargs):
        self.calls.append(url)
        parts = urlsplit(url)
        path = parts.path.removeprefix("repos/sample/project")
        args = parse_qs(parts.query)
        if self.skew is not None and kwargs.get("response") is not None:
            kwargs["response"]["github_date"] = formatdate(time.time() + self.skew, usegmt=True)
        if path == "graphql":
            if self.refs is None:
                raise APIError()
            nodes = [dict(number=n, repository=dict(nameWithOwner=repo)) for repo, n in self.refs]
            info = dict(hasNextPage=False, endCursor=None)
            refs = dict(nodes=nodes, totalCount=len(nodes), pageInfo=info)
            return dict(data=dict(repository=dict(databaseId=101, defaultBranchRef=dict(name="main"),
                                                  pullRequest=dict(closingIssuesReferences=refs))))
        if path == "user":
            return {"login": "sample"}
        if path == "":
            return self.data["repository"]
        if path == "/pulls/12":
            if self.conditional and kwargs.get("headers"):
                return None
            return self.data["pr"]
        if path == "/issues/12":
            return self.data["pr"]
        if path == "/issues/13":
            return self.data["issue"]
        if path == "/pulls/12/reviews/300":
            return self.data["reviews"][0]
        if path.endswith("/reviews"):
            if method == "POST":
                return self.review(data)
            size = int(args.get("per_page", [100])[0])
            start = (int(args.get("page", [1])[0]) - 1) * size
            return self.data["reviews"][start : start + size]
        if path.startswith("/commits/") and path.endswith("/pulls"):
            if self.data.get("containing", []) is None:
                raise APIError("HTTP 500")
            return self.data.get("containing", [])
        if path.endswith("/statuses"):
            return self.data.get("statuses", [])
        if path.endswith("/check-runs"):
            return self.data["checks"]
        rows = self.rows()
        if path.startswith("/issues/comments/"):
            for row in rows:
                if str(row["id"]) == path.split("/")[-1]:
                    if method == "PATCH":
                        row.update(data)
                        self.save(rows)
                    return dict(row, issue_url="repos/sample/project/issues/12")
            raise Missing()
        if path.endswith("/comments"):
            if method == "POST":
                row = dict(self.data["comments"][0], id=500 + len(rows), **data)
                self.save(rows + [row])
                return row
            if "since" in args:
                rows = [r for r in rows if r["updated_at"] >= args["since"][0]]
            size = int(args["per_page"][0])
            start = (int(args["page"][0]) - 1) * size
            return rows[start : start + size]
        raise AssertionError(url)


class Providers(unittest.TestCase):
    def diff_fixture(self, total, *, fail=None, move=None, patch="@@", budget=65536):
        pr = dict(self.client.data["pr"], changed_files=total, additions=17, deletions=2,
                  base=dict(ref="main", sha="b" * 40))
        self.host.layers["project"]["read_budget"] = budget
        pages = []

        def client(url, **kwargs):
            if url.endswith("/pulls/12"):
                if move and pages:
                    return dict(pr, **{move: dict(sha="c" * 40)})
                return pr
            if "/files?" in url:
                page = int(parse_qs(urlsplit(url).query)["page"][0])
                pages.append(page)
                if page == fail:
                    raise APIError()
                return [dict(filename=f"file-{i:04}", patch=patch)
                        for i in range(100 * (page - 1), min(100 * page, total))]
            return self.client(url, **kwargs)

        self.adapter.client = client
        return pages

    def assert_git(self, text):
        self.assertTrue(text.endswith("git fetch origin refs/pull/12/head main\n  git diff "
                                      + "b" * 40 + "..." + "a" * 40))

    def test_diff_budget(self):
        pages = self.diff_fixture(412, patch="é" * 174, budget=65300)
        text = self.call("pr", "diff", "12")
        self.assertLessEqual(len(text.encode()), 65300)
        self.assertIn("412 files · +17 −2", text)
        self.assertIn("files 1-180 of 412", text)
        self.assertIn("232 files, from file-0180", text)
        self.assertEqual(pages, [1, 2])
        self.assert_git(text)

    def test_diff_limit_and_failure(self):
        pages = self.diff_fixture(3412)
        text = self.call("pr", "diff", "12")
        self.assertEqual(len(pages), 30)
        self.assertIn("files 1-3000 of 3412", text)
        self.assertIn("GitHub lists at most 3000 files", text)
        self.assert_git(text)
        self.diff_fixture(412, fail=3)
        text = self.call("pr", "diff", "12")
        self.assertIn("partial · files 1-200 of 412", text)
        self.assertIn("GitHub error on page 3", text)
        self.assertNotIn("file-0200", text)
        self.assert_git(text)

    def test_diff_page_error_survives_budget_trim(self):
        self.diff_fixture(412, fail=3, budget=3000)
        text = self.call("pr", "diff", "12")
        self.assertLessEqual(len(text.encode()), 3000)
        self.assertIn("GitHub error on page 3", text)
        self.assertIn("stopped at read budget", text)
        self.assert_git(text)

    def test_diff_moved(self):
        for moved in ("head", "base"):
            self.diff_fixture(101, move=moved)
            with self.assertRaises(Failure) as exc:
                self.call("pr", "diff", "12")
            self.assertEqual(exc.exception.code, "CONFLICT")
            self.assertNotIn("file-0000", str(exc.exception))

    def test_diff_rename_and_omission(self):
        self.diff_fixture(2)
        client = self.adapter.client
        self.adapter.client = lambda path, **kw: (
            [dict(filename="new", previous_filename="old", patch="@@"),
             dict(filename="bin", status="modified", additions=2, deletions=3)]
            if "/files?" in path else client(path, **kw)
        )
        text = self.call("pr", "diff", "12")
        self.assertIn("renamed from old", text)
        self.assertIn("[patch omitted by GitHub · modified · +2 −3]", text)
        self.assertIn("Coverage · files 2 of 2 · 1 patches omitted", text)
        self.assert_git(text)

    def test_confirmed_success_supersedes_cached_failed_status(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.own()
        failure = dict(id=41, context="unit", state="failure", updated_at=iso(time.time() - 15))
        self.client.data["statuses"] = [failure]
        self.client.data["checks"]["check_runs"] = []
        self.scan()
        self.call("board", "defer", "pr:12", "WAIT", "--until", "green")
        self.assertIn("Failed check unit", self.call("report", "pr:12"))
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "success · 42")):
            self.call("pr", "tests", "publish", "12", "--context", "unit", "--state", "success", actor=1)
        report = self.call("report", "pr:12")
        self.assertNotIn("defer WAIT", report)
        self.assertNotIn("Failed check unit", report)
        self.client.data["statuses"].append(dict(failure, id=43))
        self.scan()
        self.assertIn("Failed check unit", self.call("report", "pr:12"))

    def test_failed_local_status_before_poll(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.own()
        self.scan()
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "failure · 42")):
            self.call("pr", "tests", "publish", "12", "--context", "unit", "--state", "failure", actor=1)
        self.client.calls.clear()
        text = self.call("pr", "tests", "12")
        self.assertIn("status · unit · failure · manual", text)
        self.assertIn("Failed check unit at head", text)
        self.assertEqual(self.client.calls, [])

    def failed_actions(self, count=1, *, event="pull_request", failed="", moved=False):
        self.own()
        url = "https://github.com/sample/project/actions/runs/123/job/"
        self.client.data["checks"]["check_runs"] = [
            dict(id=i, name=f"unit-{i}", conclusion="failure", head_sha="a" * 40,
                 details_url=url + str(i), pull_requests=[dict(number=12, base={"sha": "c" * 40})])
            for i in range(456, 456 + count)
        ]
        self.scan()
        calls = []

        def client(path, **kwargs):
            calls.append(path)
            self.assertNotIn("rerun", path)
            self.assertGreater(kwargs["timeout"], 0)
            self.assertLessEqual(kwargs["timeout"], 8)
            if failed and failed in path:
                raise APIError("timeout")
            if "/jobs/" in path:
                return dict(head_sha=("b" if moved else "a") * 40, run_id=123, run_attempt=2,
                            html_url=url + path.split("/")[-1],
                            steps=[dict(name="Build", conclusion="success"),
                                   dict(name="Unit tests", conclusion="failure")])
            self.assertTrue(path.endswith("/actions/runs/123"))
            return dict(event=event)

        self.adapter.client = client
        return calls

    def test_failed_actions_details(self):
        calls = self.failed_actions(6)
        self.call("report", "pr:12")
        self.call("pr", "tests", "12", dry_run=True)
        self.assertFalse(calls)
        text = self.call("pr", "tests", "12")
        self.assertTrue(text.startswith("Test details · head " + "a" * 40))
        self.assertIn("attempt 2 · covers head merged into base " + "c" * 40, text)
        self.assertIn("run https://github.com/sample/project/actions/runs/123/job/456", text)
        self.assertIn("failed step · Unit tests", text)
        self.assertNotIn("failed step · Build", text)
        self.assertIn("gh run view 123 --repo sample/project --job 456 --log-failed", text)
        self.assertIn("unit-461 · failure · details unavailable", text)
        self.assertEqual(sum("/jobs/" in path for path in calls), 5)
        self.assertEqual(sum("/runs/" in path for path in calls), 1)

    def test_failed_actions_timeout(self):
        calls = self.failed_actions(failed="/jobs/")
        text = self.call("pr", "tests", "12")
        self.assertIn("details unavailable · gh run view 123 --repo sample/project --log-failed", text)
        self.assertIn("Tests at head", text)
        self.assertEqual(len(calls), 1)

    def test_failed_actions_other_head(self):
        calls = self.failed_actions(moved=True)
        text = self.call("pr", "tests", "12")
        self.assertIn("job is for another head " + "b" * 40, text)
        self.assertNotIn("failed step", text)
        self.assertEqual(len(calls), 1)

    def test_failed_actions_no_run(self):
        self.failed_actions(failed="/runs/")
        text = self.call("pr", "tests", "12")
        self.assertIn("coverage unknown · details unavailable", text)
        self.assertIn("--log-failed", text)

    def test_failed_actions_push(self):
        self.failed_actions(event="push")
        self.assertIn("covers head only", self.call("pr", "tests", "12"))

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.tmp / "home"))
        )
        root = self.tmp / "repo"
        path = repo(root)
        board = dict(repo="sample/project", repo_id=101, lanes=["x"])
        self.project = dict(
            id="p7",
            account="sample",
            bots=["service"],
            boards={"main": board, "other": board},
            adapters={"forge": "github"},
        )
        (path / "project.jsonc").write_text(json.dumps(self.project))
        projects.register(root, "dev", "test")
        self.host = Host(projects.resolve(root))
        self.addCleanup(self.close)
        self.client = Replay(self.tmp / "remote")
        self.adapter = self.host.providers["github"]
        self.adapter.client = self.client
        self.enterContext(patch("aos.adapters.github.SETTLE", 0))
        self.host.providers["github-issues"].client = self.client
        retry_fixture_writes(self.host.store)
        self.db = self.host.store.db
        self.ensure = self.enterContext(patch("aos.host.sync.ensure"))
        self.source = topics.source(self.host.layers, "pr:sample/project#12")
        self.people = [Instance("dev", claims.identity(), str(i)) for i in range(3)]

    def close(self):
        self.host.close()
        if hasattr(self.host.writer, "worker"):
            self.host.writer.worker.wait(timeout=5)

    def call(self, *words, actor=0, **flags):
        return self.host.dispatch(words, instance=self.people[actor], **flags)[0]

    def one(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def direct_sender(self):
        self.enterContext(patch("aos.core.actions.claims.gone", return_value=True))
        self.enterContext(patch("aos.host.actions.Sender", return_value=self.adapter))
        self.enterContext(patch.object(self.adapter, "identity", claims.identity(), create=True))
        self.enterContext(patch.object(self.adapter, "close", create=True))
        return patch.object(self.adapter, "push",
                     side_effect=lambda attempt, payload: self.adapter.execute(attempt, 5))

    def test_create_draft(self):
        from aos.adapters.github import Rejected

        bodies = []

        def send(path, method="GET", data=None, **kwargs):
            if "/commits/" in path:
                return dict(sha="a"*40)
            if method == "POST":
                bodies.append(data)
                if len(bodies) == 3:
                    raise Rejected("HTTP 422")
                return dict(number=12, head=dict(sha="b"*40))
            return self.client(path)

        args = ("pr", "create", "--branch", "b", "--title", "title")
        with self.direct_sender(), patch.object(self.adapter, "client", send):
            self.assertEqual(self.call(*args)["head"], "b"*40)
            self.call(*args, "--draft")
            with self.assertRaises(Failure) as error:
                self.call(*args, "--draft")
        self.assertNotIn("draft", bodies[0])
        self.assertIs(bodies[1]["draft"], True)
        self.assertEqual(error.exception.code, "REJECTED")
        self.assertEqual(self.one("SELECT count(*) FROM outbox"), 0)

    def test_draft_rejection_text(self):
        from subprocess import CompletedProcess
        from aos.adapters.github import api, Rejected

        reply = CompletedProcess([], 1, b"", b"gh: Drafts unavailable (HTTP 422)")
        with patch("subprocess.run", return_value=reply), self.assertRaisesRegex(Rejected, "Drafts unavailable"):
            api("repos/sample/project/pulls", "POST", dict(draft=True))

    def test_ready_read_unavailable(self):
        def send(path, *args, **kwargs):
            if path.endswith("/pulls/12") and path in self.client.calls:
                raise APIError()
            return self.client(path, *args, **kwargs)

        with self.direct_sender(), patch.object(self.adapter, "client", send), self.assertRaises(Failure) as error:
            self.call("pr", "ready", "12")
        self.assertEqual(error.exception.code, "UNAVAILABLE")
        self.assertNotIn("graphql", self.client.calls)
        self.assertFalse(self.one("SELECT count(*) FROM workflow WHERE category='ready'"))

    def test_ready_closed(self):
        self.client.data["pr"].update(state="closed")
        with self.direct_sender(), self.assertRaises(Failure) as error:
            self.call("pr", "ready", "12")
        self.assertEqual(error.exception.code, "REJECTED")
        self.assertIn("PR closed", error.exception.details["proof"])
        self.assertNotIn("graphql", self.client.calls)

    def test_ready_transition(self):
        pr = self.client.data["pr"]
        pr.update(draft=True, node_id="opaque")
        mutations = []

        def send(path, method="GET", data=None, **kwargs):
            if path == "graphql":
                mutations.append(data)
                pr.update(draft=False, head=dict(sha="b"*40))
                return dict(data={})
            return self.client(path)

        with self.direct_sender(), patch.object(self.adapter, "client", send):
            with self.assertRaises(Failure) as error:
                self.call("pr", "ready", "12", "--head", "b"*40)
            self.assertEqual(error.exception.code, "CONFLICT")
            self.assertFalse(self.one("SELECT count(*) FROM workflow"))
            receipt, warnings = self.host.dispatch(["pr", "ready", "12"], instance=self.people[0])
            self.assertEqual(receipt["head"], "a"*40)
            self.assertNotIn("Readiness not recorded", warnings)
            self.assertIn("head moved to " + "b"*40, str(warnings))
            self.assertEqual(self.one("SELECT head FROM workflow WHERE category='ready'"), "a"*40)
            self.assertIn("Readiness not recorded", self.call("report", "pr:12"))
            self.assertIn("already ready", self.call("pr", "ready", "12")["proof"])
            self.assertEqual(self.one("SELECT count(*) FROM workflow WHERE category='ready'"), 2)
        self.assertEqual(len(mutations), 1)
        self.assertEqual(mutations[0]["variables"], dict(id="opaque"))
        self.assertIn("markPullRequestReadyForReview", mutations[0]["query"])

    def test_ready_lost(self):
        pr = self.client.data["pr"]
        pr.update(draft=True, node_id="opaque")

        def send(path, *args, **kwargs):
            if path == "graphql":
                raise APIError()
            return self.client(path)

        def lost():
            with self.assertRaises(Failure) as error:
                self.call("pr", "ready", "12")
            self.assertEqual(error.exception.code, "UNCERTAIN")
            op = error.exception.details["attempt"]
            self.assertEqual(error.exception.details["next"], "aos pr ready --inspect " + op)
            return op

        with self.direct_sender(), patch.object(self.adapter, "client", send):
            first = lost()
            self.assertEqual(first, lost())
            pr.update(head=dict(sha="b"*40))
            second = lost()
            self.assertNotEqual(first, second)
            with self.assertRaises(Failure) as error:
                self.call("pr", "ready", "--inspect", second)
            self.assertEqual(error.exception.details["status"], "absent")
            pr["draft"] = False
            self.assertEqual(self.call("pr", "ready", "--inspect", first)["status"], "confirmed")
            self.assertEqual(self.one("SELECT head FROM workflow WHERE category='ready'"), "a"*40)

    def own(self):
        key = self.call(
            "board", "assign", "pr:12", "--role", "owner", "--lane", "x"
        ).split()[2]
        self.call("seat", "start", "owner", "--assignment", key, actor=1)

    def scan(self):
        for _ in range(10):
            page = poll.refresh(
                self.host.store, self.source.key, self.adapter, interval=0
            )
            if page.coverage != "scanning":
                return page
        self.fail("unbounded scan")

    def finish_pr(self):
        """Read an assigned PR to its merged state, then drop every need for it."""
        self.db.execute("UPDATE assignments SET created=created-60")
        self.client.data["pr"].update(state="closed", merged=True, merged_at=iso(time.time() - 10))
        self.scan()
        self.db.execute("UPDATE sources SET due=1")
        self.db.execute("UPDATE obligations SET closed='test' WHERE closed IS NULL")

    def merged_remotely(self, *others, head="a"*40):
        """GitHub shows PR 12 as merged. `others` are the PRs that contain its head."""
        self.offer = self.enterContext(patch.object(self.host.store.history, "offer"))
        at = int(time.time()) - 10
        self.client.data["pr"].update(state="closed", merged=True, merged_at=iso(at), updated_at=iso(at))
        self.client.data["pr"]["head"] = dict(self.client.data["pr"]["head"], sha=head)
        self.client.data["containing"] = [dict(number=12, merged_at=iso(at), base=dict(ref="main"))] + [
            dict(number=number, merged_at=None if age is None else iso(at - age), base=dict(ref=base))
            for number, age, base in others
        ]
        return at

    def merges(self):
        """The stored merge events, as the history gets them."""
        return [e["data"] | {"topic": e["topic"], "seat": e["seat_id"]} for call in self.offer.call_args_list
                for e in call.args[0] if e["type"] == "workflow.recorded" and e["data"]["kind_name"] == "pr merge"]

    def test_train_merge(self):
        self.own()
        self.scan()
        at = self.merged_remotely((40, 2, "main"), (41, None, "main"), (42, 9, "other"), (43, 0, "main"),
                                  (44, -5, "main"))
        for _ in range(3):
            self.scan()
            self.client.data["pr"].update(updated_at=iso(time.time()), title="Edited")
        self.assertEqual(sum("/commits/" in url and "/pulls?" in url for url in self.client.calls), 1)
        row = tuple(self.db.execute("SELECT kind,head,actor,operation FROM workflow").fetchone())
        self.assertEqual(row, ("pr merge", "a"*40, "system", None))
        self.assertIn("merged on GitHub with pr:sample/project#40", self.call("report", "pr:12"))
        event, = self.merges()
        self.assertEqual(event, dict(kind_name="pr merge", head="a"*40, observed=True, merged_at=at,
                                     train="pr:sample/project#40", seat="system",
                                     topic=self.source.topic))

    def test_merge_outside_aos(self):
        self.own()
        self.scan()
        self.merged_remotely((41, None, "main"), (44, -5, "main"), head="b"*40)
        self.scan()
        event, = self.merges()
        self.assertEqual((event["head"], event["observed"]), ("b"*40, True))
        self.assertNotIn("train", event)

    def test_train_that_github_lists_late(self):
        self.own()
        self.scan()
        at = self.merged_remotely((40, 2, "main"))
        rows, self.client.data["containing"] = self.client.data["containing"], []
        # GitHub's clock can be ahead. The wait has a limit.
        for now, wait in ((at + 3, 17), (at - 500, 20)):
            with patch("aos.adapters.github.SETTLE", 20), patch("aos.adapters.github.time") as clock:
                clock.time.return_value = now
                clock.sleep.side_effect = lambda seconds: self.client.data.update(containing=rows)
                name = self.adapter.train(self.source, dict(head="a"*40, target="main", merged_at=at))
                self.assertEqual(name, "pr:sample/project#40")
                clock.sleep.assert_called_once_with(wait)
            # Another PR with the same head can show before the train.
            self.client.data["containing"] = [dict(rows[0], number=41)]
        with patch("aos.adapters.github.SETTLE", 20), patch("aos.adapters.github.time") as clock:
            self.client.data["containing"] = []
            clock.time.return_value = at + 21
            self.assertEqual(self.adapter.train(self.source, dict(head="a"*40, target="main", merged_at=at)), "")
            clock.sleep.assert_not_called()
            self.client.data["containing"] = rows
            clock.time.return_value = at + 1
            self.assertTrue(self.adapter.train(self.source, dict(head="a"*40, target="main", merged_at=at)))
            clock.sleep.assert_not_called()

    def test_train_tie_has_no_name(self):
        self.own()
        self.scan()
        self.merged_remotely((40, 2, "main"), (41, 2, "main"))
        self.scan()
        self.assertEqual(self.one("SELECT detail FROM workflow"), "merged on GitHub, not by aos")

    def test_old_merge_is_not_recorded(self):
        self.merged_remotely((40, 2, "main"))
        self.own()
        self.scan()
        self.client.data["pr"].update(updated_at=iso(time.time()), title="Edited")
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM workflow"), 0)

    def test_created_pr_merged_before_first_poll(self):
        self.own()
        self.db.execute("""INSERT INTO workflow VALUES('e',?,?,'pr create','','s',1,'op','created')""",
                        (self.source.topic, "a"*40))
        self.merged_remotely((40, 2, "main"))
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM workflow WHERE kind='pr merge'"), 1)

    def test_train_lookup_failure_delays_then_records(self):
        self.own()
        self.scan()
        self.merged_remotely()
        self.client.data["containing"] = None
        for failures in range(3):
            self.db.execute("UPDATE sources SET due=0")
            with self.assertRaises(APIError):
                self.scan()
            self.assertEqual(self.one("SELECT count(*) FROM workflow"), 0)
        self.db.execute("UPDATE sources SET due=0")
        self.scan()
        self.assertEqual(self.one("SELECT detail FROM workflow"), "merged on GitHub, not by aos")

    def test_train_lookup_count_ignores_other_failures(self):
        self.own()
        self.scan()
        self.merged_remotely((40, 2, "main"))
        rows, self.client.data["containing"] = self.client.data["containing"], None
        self.db.execute("UPDATE feeds SET failures=9,error='source unavailable · HTTP 502'")
        with self.assertRaises(APIError):
            self.scan()
        self.client.data["containing"] = rows
        self.db.execute("UPDATE sources SET due=0")
        self.scan()
        self.assertIn("#40", self.one("SELECT detail FROM workflow"))

    def test_train_lookup_unclear(self):
        row = lambda number, at, base="main": dict(number=number, merged_at=at, base=dict(ref=base))
        t1, t2 = "2027-01-01T00:00:01Z", "2027-01-01T00:00:02Z"
        at = datetime.fromisoformat(t2).timestamp()
        many = [row(100 + i, None) for i in range(200)]

        def find(rows):
            def client(url):
                page = int(parse_qs(urlsplit(url).query)["page"][0])
                return rows[24 * (page - 1): 24 * page]
            return containing(client, "sample/project", 12, "a"*40, "main", at)

        self.assertEqual(find([row(12, t2), row(40, t1)]), 40)
        self.assertEqual(find(many[:30] + [row(40, t1)]), 40)
        self.assertIsNone(find([row(12, t2), row(41, None), row(42, t1, "other")]))
        # Two PRs with one head that merged in the same second would name each other.
        self.assertIs(find([row(12, t2), row(40, t2)]), UNCLEAR)
        self.assertIs(find([row(40, t1), row(41, t1)]), UNCLEAR)
        self.assertIs(find([row(40, t1), *many]), UNCLEAR)

    def test_train_lookup_count_survives_other_failures(self):
        self.own()
        self.scan()
        self.merged_remotely()
        self.client.data["containing"] = None
        broken = Mock(side_effect=APIError("HTTP 502"))
        for count in range(1, 4):
            self.db.execute("UPDATE sources SET due=0")
            with self.assertRaises(APIError):
                self.scan()
            self.db.execute("UPDATE sources SET due=0")
            with patch.object(self.adapter, "client", broken), self.assertRaises(APIError):
                self.scan()
            error = self.one("SELECT error FROM feeds")
            self.assertIn("HTTP 502", error)
            self.assertEqual(error.count(f"train lookup {count}"), 1)
        self.db.execute("UPDATE sources SET due=0")
        self.scan()
        self.assertEqual(self.one("SELECT detail FROM workflow"), "merged on GitHub, not by aos")

    def test_poll_records_merge_between_preflight_and_dispatch(self):
        self.own()
        self.scan()
        candidate = self.adapter.candidate

        def late(*args, **kwargs):
            found = candidate(*args, **kwargs)
            if not hasattr(self, "offer"):
                self.merged_remotely((40, 2, "main"))
                self.scan()
            return found

        with self.direct_sender() as push, patch.object(self.adapter, "candidate", late), \
                self.assertRaises(Failure) as error:
            self.call("pr", "merge", "12", "--head", "a"*40, actor=1)
        self.assertIn("already merged", error.exception.details["message"])
        push.assert_not_called()
        event, = self.merges()
        self.assertEqual(event["train"], "pr:sample/project#40")

    def test_inspection_does_not_claim_a_train_merge(self):
        self.own_merge("train")
        event, = self.merges()
        self.assertEqual((event["train"], event["seat"]), ("pr:sample/project#40", "system"))

    def test_held_train_wins_over_a_weaker_inspection(self):
        self.own_merge("train", containing=[])
        event, = self.merges()
        self.assertEqual((event["train"], event["seat"]), ("pr:sample/project#40", "system"))

    def test_inspection_names_the_train_that_the_poll_missed(self):
        train = dict(number=40, merged_at=iso(time.time() - 60), base=dict(ref="main"))
        self.own_merge("train", seen=[], containing=[train])
        event, = self.merges()
        self.assertEqual((event["train"], event["seat"]), ("pr:sample/project#40", "system"))

    def own_merge(self, status, seen=((40, 2, "main"),), **remote):
        """A seat's merge of PR 12 that has no known result."""
        self.own()
        self.scan()
        with patch("aos.host.sync.Sender.push", return_value=Outcome("uncertain", "lost")), \
                self.assertRaises(Failure) as error:
            self.call("pr", "merge", "12", "--head", "a"*40, actor=1)
        self.assertEqual(error.exception.code, "UNCERTAIN")
        self.merged_remotely(*() if status == "confirmed" else seen)
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM workflow"), 0)
        operation = error.exception.details["attempt"]
        if status == "resolved":
            self.enterContext(patch("aos.core.sync.claims.gone", return_value=True))
            self.call("inbox", "resolve", operation)
            return
        self.db.execute("UPDATE attempts SET until=0")
        self.client.data.update(remote)
        answer = self.adapter.inspect_action
        if status == "train":
            self.client.data["pr"]["merge_commit_sha"] = "c"*40
        else:
            answer = Mock(return_value=Outcome(status, "x", True))
        with patch("aos.core.claims.gone", return_value=True), patch.object(self.adapter, "inspect_action", answer):
            try:
                self.call("pr", "merge", "--inspect", operation, actor=1)
            except Failure as exc:
                self.assertEqual(exc.details["status"], "absent")
                if status == "train":
                    self.assertIn("not by this attempt", exc.details["proof"])

    def test_own_merge_confirmed_late_is_the_only_record(self):
        self.own_merge("confirmed")
        self.client.data["pr"].update(updated_at=iso(time.time()), title="Edited")
        self.scan()
        event, = self.merges()
        self.assertNotIn("observed", event)
        self.assertNotEqual(event["seat"], "system")
        self.assertNotIn("held_merge", self.one("SELECT details FROM facts WHERE kind='state'"))

    def test_own_merge_absent_releases_the_held_record(self):
        self.own_merge("absent")
        self.client.data["pr"].update(updated_at=iso(time.time()), title="Edited")
        self.scan()
        event, = self.merges()
        self.assertEqual((event["train"], event["seat"]), ("pr:sample/project#40", "system"))

    def test_own_merge_resolved_by_hand_releases_the_held_record(self):
        self.own_merge("resolved")
        event, = self.merges()
        self.assertEqual((event["train"], event["seat"]), ("pr:sample/project#40", "system"))

    def polled(self):
        from aos.host.duties import Duties

        duties = Duties(self.host)
        duties.slots = 4

        def occupy(key, inspection=None):
            # A running child keeps the next turn on the next due source.
            duties.active[key] = (Mock(**{"poll.return_value": None}), float("inf"))

        with patch.object(duties, "launch", side_effect=occupy) as launch, \
                patch.object(duties, "threads_due", return_value=False):
            self.db.execute("UPDATE maintenance SET swept=?,backed=?", (time.time(), time.time()))
            for _ in range(3):
                duties.turn()
        # These workers never start, so their reservations would stay.
        self.db.execute("DELETE FROM leases WHERE holder LIKE 'reserved:%'")
        return self.source.key in [c.args[0] for c in launch.call_args_list]

    def batch_fixture(self):
        self.own()
        self.client.data["checks"]["check_runs"] = [dict(id=4, name="test", head_sha="a"*40,
            conclusion="success", completed_at=iso(time.time()-5))]
        self.scan()
        self.db.execute("UPDATE sources SET due=1")
        self.summary = dict(updatedAt=iso(time.time()), state="OPEN", title="One",
                            comments=dict(totalCount=1, nodes=[dict(id="c", updatedAt=iso(time.time()))]),
                            labels=dict(totalCount=0, nodes=[]), headRefOid="a"*40, baseRefOid="b"*40,
                            baseRefName="main", isDraft=False, mergeable="MERGEABLE",
                            reviews=dict(totalCount=1, nodes=[dict(id="r", state="APPROVED")]),
                            commits=dict(nodes=[dict(commit=dict(statusCheckRollup=dict(state="SUCCESS")))]))
        self.response = dict(databaseId=101, t0=self.summary)
        self.graph = Mock(return_value=dict(data=dict(repository=self.response)))
        self.adapter.client = self.graph

    def batch(self):
        poll.batch(self.host.store, self.source.key, self.adapter, 45, 60)

    def warm(self):
        self.batch_fixture()
        self.batch()  # Old cursor. Capture a baseline before the next REST read.
        self.assertEqual(self.one("SELECT due FROM sources"), 0)
        self.adapter.client = self.client
        self.scan()
        self.adapter.client = self.graph
        self.db.execute("UPDATE sources SET due=1")

    def test_summary_before_rest_and_changes(self):
        self.warm()
        saved = self.one("SELECT cursor FROM feeds")
        self.batch()
        self.assertGreater(self.one("SELECT due FROM sources"), time.time())
        for field, value in dict(state="CLOSED", title="Two", isDraft=True, mergeable="CONFLICTING",
                                 headRefOid="c"*40, baseRefOid="d"*40, baseRefName="other",
                                 labels=dict(totalCount=1, nodes=[dict(name="bug")]),
                                 comments=dict(totalCount=0, nodes=[]),
                                 reviews=dict(totalCount=1, nodes=[dict(id="r", state="DISMISSED")]),
                                 commits=dict(nodes=[dict(commit=dict(statusCheckRollup=dict(state="FAILURE")))])).items():
            with self.subTest(field=field), patch.dict(self.summary, {field:value}):
                self.db.execute("UPDATE feeds SET cursor=?", (saved,))
                self.db.execute("UPDATE sources SET due=1")
                self.batch()
                self.assertEqual(self.one("SELECT due FROM sources"), 0)

    def test_summary_fallback_and_deadline(self):
        self.warm()
        saved = self.one("SELECT cursor FROM feeds")
        for result in [None, dict(errors=[{}], data=dict(repository=self.response)),
                       dict(data=dict(repository=dict(databaseId=102, t0=self.summary))),
                       dict(data=dict(repository=dict(databaseId=101, t0=None))),
                       dict(data=dict(repository=dict(databaseId=101, t0={}))), APIError()]:
            self.graph.side_effect = [result]
            self.db.execute("UPDATE feeds SET cursor=?", (saved,))
            self.db.execute("UPDATE sources SET due=1")
            self.batch()
            self.assertEqual(self.one("SELECT due FROM sources"), 0)
            self.assertIsNone(polling.limited(self.host.store.root))
        self.graph.side_effect = None
        self.db.execute("UPDATE feeds SET cursor=json_set(?, '$.through', ?)", (saved,time.time()-301))
        self.db.execute("UPDATE sources SET due=1")
        self.batch()
        self.assertEqual(self.one("SELECT due FROM sources"), 0)

    def test_summary_partial_and_check_states(self):
        self.batch_fixture()
        issue = topics.source(self.host.layers, "issue:sample/project#13")
        self.response["t1"] = self.summary
        self.graph.return_value["errors"] = [dict(path=["repository", "t0", "reviews"])]
        values = self.adapter.summaries([self.source, issue])
        self.assertTrue(values[issue.key])
        self.assertNotIn(self.source.key, values)
        self.graph.return_value.pop("errors")
        for rollup in (None, dict(state="PENDING"), dict(state="EXPECTED"), dict(state="UNKNOWN")):
            self.summary["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = rollup
            self.assertFalse(self.adapter.summaries([self.source]).get(self.source.key))

    def test_summary_quota_does_not_stop_rest(self):
        self.warm()
        self.refuse("graphql", headers="X-RateLimit-Remaining: 0\r\nX-RateLimit-Reset: 123")
        self.batch()
        self.assertEqual(self.one("SELECT due FROM sources"), 0)
        self.db.execute("UPDATE feeds SET cursor=json_remove(cursor,'$.closing')")
        self.scan()
        self.assertIsNone(polling.limited(self.host.store.root))

    def test_summary_comment_and_review_changes(self):
        self.warm()
        saved = self.one("SELECT cursor FROM feeds")
        comment = self.summary["comments"]["nodes"][0]
        for field, value in [
            ("comments", dict(totalCount=2, nodes=[dict(comment, id="new")])),
            ("comments", dict(totalCount=1, nodes=[dict(comment, updatedAt=iso(time.time()-60))])),
            ("comments", dict(totalCount=0, nodes=[])),
            ("reviews", dict(totalCount=2, nodes=[dict(id="new", state="COMMENTED")])),
        ]:
            with self.subTest(value=value), patch.dict(self.summary, {field: value}):
                self.db.execute("UPDATE feeds SET cursor=?", (saved,))
                self.db.execute("UPDATE sources SET due=1")
                self.batch()
                self.assertEqual(self.one("SELECT due FROM sources"), 0)
                if not value["totalCount"]:
                    self.assertTrue(json.loads(self.one("SELECT cursor FROM feeds"))["full"])

    def test_summary_concurrent_wait_and_explicit_read(self):
        self.warm()
        def concurrent(*args, **kwargs):
            self.batch()
            self.db.execute("UPDATE sources SET due=0")
            return dict(data=dict(repository=self.response))
        self.graph.reset_mock()
        self.graph.side_effect = concurrent
        self.batch()
        self.assertEqual(self.graph.call_count, 1)
        self.assertEqual(self.one("SELECT due FROM sources"), 0)

    def test_summary_twenty_topics_one_worker(self):
        from aos.host import duties

        self.warm()
        self.enterContext(patch("time.time", return_value=time.time()))
        self.client.save([])
        self.graph.reset_mock()
        for number in range(13, 32):
            source = topics.source(self.host.layers, f"issue:sample/project#{number}")
            self.host.store.write(lambda tx: topics.subscribe(tx, source, created=True))
            self.response[f"t{number-12}"] = self.summary

        def read(url, *args, **kwargs):
            if url == "graphql" and "closingIssuesReferences" not in args[1]["query"]:
                return self.graph(url, *args, **kwargs)
            if url.rsplit("/", 1)[-1].isdigit() and "/issues/" in url:
                self.client.calls.append(url)
                return dict(self.client.data["issue"], id=int(url.rsplit("/",1)[1]))
            return self.client(url, *args, **kwargs)

        self.adapter.client = self.host.providers["github-issues"].client = read
        self.db.execute("UPDATE maintenance SET swept=?,backed=?", (time.time(), time.time()))

        def run(command, **kwargs):
            layers = projects.resolve(pinned=json.loads(command[-1]))
            layers.providers = self.host.providers
            duties.work(self.host.store, layers, self.host.store.project)
            return Mock(**{"poll.return_value": 0})

        wait = duties.Duties(self.host)
        with patch.object(wait, "threads_due", return_value=False), patch("subprocess.Popen", side_effect=run) as workers:
            for _ in range(25):
                wait.turn()
            self.db.execute("UPDATE sources SET due=0")
            workers.reset_mock()
            self.client.calls.clear()
            for _ in range(25):
                wait.turn()
            self.assertEqual((workers.call_count, len(self.client.calls)), (20, 46))
            self.db.execute("UPDATE sources SET due=1")
            for _ in range(25):
                wait.turn()
            self.assertEqual(self.one("SELECT count(*) FROM sources WHERE due % 60 != 0"), 0)
            self.db.execute("UPDATE sources SET due=1")
            self.db.execute("UPDATE feeds SET observed=1")
            workers.reset_mock()
            self.graph.reset_mock()
            self.client.calls.clear()
            for _ in range(4):
                wait.turn()
            self.assertEqual((workers.call_count, self.graph.call_count, self.client.calls), (1, 1, []))
            self.assertEqual(self.one("SELECT count(*) FROM feeds WHERE observed>1 AND coverage='complete'"), 20)

    def test_summary_batches_are_bounded(self):
        self.batch_fixture()
        for number in range(13, 47):
            source = topics.source(self.host.layers, f"issue:sample/project#{number}")
            self.host.store.write(lambda tx: topics.subscribe(tx, source, created=True))
        self.db.execute("UPDATE sources SET cursor=1,complete=1,due=1")
        self.db.execute("UPDATE feeds SET coverage='complete'")
        self.batch()
        self.assertEqual(self.one("SELECT count(*) FROM sources WHERE due=0"), 32)
        self.batch()
        self.assertEqual(self.one("SELECT count(*) FROM sources WHERE due=0"), 35)
        self.assertEqual(self.graph.call_count, 2)

    def test_summary_requires_complete_and_settled(self):
        self.warm()
        for state in ("pending", "unknown"):
            self.db.execute("UPDATE topics SET last_checks=?", (json.dumps(["a"*40, {"test":state}]),))
            self.db.execute("UPDATE sources SET due=1")
            self.graph.reset_mock()
            self.batch()
            self.assertFalse(self.graph.called)
            self.assertFalse(self.one(f"SELECT {polling.BATCHABLE} FROM sources s JOIN feeds f ON s.id=f.id"))
        self.db.execute("UPDATE topics SET last_checks=?", (json.dumps(["a"*40, {"test":"success"}]),))
        for update in ("UPDATE sources SET due=0", "UPDATE sources SET complete=0",
                       "UPDATE feeds SET coverage='scanning'", "UPDATE feeds SET error='failed'"):
            self.db.execute("UPDATE sources SET due=1,complete=cursor")
            self.db.execute("UPDATE feeds SET coverage='complete',error=NULL")
            self.db.execute(update)
            self.assertFalse(self.one(f"SELECT {polling.BATCHABLE} FROM sources s JOIN feeds f ON s.id=f.id"))

    def test_finished_unfollowed_topic_is_not_polled_and_rearms(self):
        self.own()
        self.finish_pr()
        self.assertEqual(self.one("SELECT status FROM assignments"), "done")
        self.assertFalse(self.polled())
        report = self.call("report", "pr:12")
        self.assertIn("idle, finished and unfollowed", report)
        # The report asked for one read.
        self.assertEqual(self.one("SELECT due FROM sources"), 0)
        self.assertTrue(self.polled())

        self.db.execute("UPDATE sources SET due=1")
        self.assertFalse(self.polled())
        self.db.execute("UPDATE feeds SET observed=observed-?", (polling.IDLE_SECONDS,))
        self.db.execute("UPDATE topics SET ended_at=ended_at-?", (polling.IDLE_SECONDS,))
        self.assertTrue(self.polled(), "a slow read still notices a reopen")

    def test_finished_topic_that_a_seat_needs_is_still_polled(self):
        self.own()
        self.finish_pr()
        self.assertFalse(self.polled())
        self.call("inbox", "follow", "pr:12", "--until", "changed", actor=1)
        self.assertTrue(self.polled())
        self.call("inbox", "unfollow", "pr:12", actor=1)
        self.assertFalse(self.polled())
        self.call("board", "assign", "pr:12", "--role", "reviewer", "--lane", "x")
        self.assertTrue(self.polled())
        self.db.execute("UPDATE assignments SET status='done'")
        self.db.execute("UPDATE topics SET ended_at=NULL")
        self.assertTrue(self.polled(), "a reopened topic is live again")

    def test_open_mail_alone_keeps_a_finished_topic_on_a_slow_schedule(self):
        self.own()
        owner = self.one("SELECT s.alias FROM seats s JOIN assignments a ON a.claimant=s.id")
        self.call("inbox", "ask", "pr:12", f"{owner} a late question?", "--local")
        self.finish_pr()
        self.db.execute("""UPDATE obligations SET closed=NULL WHERE subject IN
                           (SELECT id FROM messages WHERE topic=?)""", (self.source.topic,))
        self.assertTrue(self.one("SELECT count(*) FROM obligations WHERE closed IS NULL"))
        self.db.execute("UPDATE sources SET due=1")
        self.assertFalse(self.polled())
        report = self.call("report", "pr:12")
        wait = int(report.split("next poll ")[1].split("s")[0])
        self.assertTrue(polling.MAIL_SECONDS - 60 < wait <= polling.MAIL_SECONDS, report)
        self.db.execute("UPDATE sources SET due=?", (time.time() + 1800,))
        report = self.call("report", "pr:12")
        self.assertGreater(int(report.split("next poll ")[1].split("s")[0]), 1700, "a longer interval still counts")
        self.db.execute("UPDATE sources SET due=1")
        self.db.execute("UPDATE feeds SET observed=observed-?", (polling.MAIL_SECONDS,))
        self.db.execute("UPDATE topics SET ended_at=ended_at-?", (polling.MAIL_SECONDS,))
        self.assertTrue(self.polled())
        self.db.execute("UPDATE obligations SET closed='test' WHERE closed IS NULL")
        self.assertFalse(self.polled(), "without the mail the topic rests for hours")

    def worker(self, duration=45):
        """Run one poll worker. Return the coverage after each of its pages."""
        from aos.host import duties

        layers = dict(key=self.source.key, lease=duration, provider=self.source.provider, interval=60)
        layers = type("Layers", (dict,), {"providers": self.host.providers})(layers)
        pages, refresh = [], poll.refresh

        def spy(*args):
            page = refresh(*args)
            pages.append((page and page.coverage, args[3]))
            return page

        with patch.object(poll, "refresh", side_effect=spy):
            duties.work(self.host.store, layers, self.host.store.project)
        return pages

    def test_one_worker_reads_all_pages_of_a_source(self):
        self.own()
        self.host.store.wake_targets.clear()
        pages = self.worker()
        self.assertEqual([page for page, _ in pages], ["scanning"] * 3 + ["complete"])
        self.assertEqual(self.one("SELECT coverage FROM feeds"), "complete")
        # A later page never gets more time than the parent gives the worker.
        left = [duration for _, duration in pages]
        self.assertEqual(left, sorted(set(left), reverse=True))

    def test_worker_leaves_a_long_scan_to_the_next_one(self):
        self.own()
        self.host.store.wake_targets.clear()
        clock = time.monotonic()
        with patch.object(poll.time, "monotonic", side_effect=lambda: clock):
            real = poll.refresh

            def slow(*args):
                nonlocal clock
                page = real(*args)
                clock += 30
                return page

            with patch.object(poll, "refresh", side_effect=slow) as refresh:
                poll.scan(self.host.store, self.source.key, self.adapter, 45, 60)
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(self.one("SELECT coverage FROM feeds"), "scanning")
        self.assertLessEqual(self.one("SELECT due FROM sources"), time.time())

    def test_worker_stops_early_to_wake_a_thread(self):
        self.own()
        self.host.store.wake_targets.clear()
        real = poll.refresh

        def mail(*args):
            page = real(*args)
            self.host.store.wake_targets.add("seat")
            return page

        with patch.object(poll, "refresh", side_effect=mail) as refresh:
            poll.scan(self.host.store, self.source.key, self.adapter, 45, 60)
        self.assertEqual(refresh.call_count, 1)

    def test_hold_keeps_a_finished_topic_polled_until_resume(self):
        self.own()
        self.finish_pr()
        self.db.execute("UPDATE topics SET ended_at=ended_at-1")
        self.assertFalse(self.polled())
        ref = self.call("board", "hold", "pr:12", "WAIT").split()[0]
        # The notice ages out. The hold itself stays active.
        self.db.execute("UPDATE mail SET expires=1")
        self.db.execute("UPDATE obligations SET closed='expired' WHERE closed IS NULL")
        self.assertTrue(self.polled())
        self.call("board", "resume", ref)
        self.db.execute("UPDATE obligations SET closed='test' WHERE closed IS NULL")
        self.assertFalse(self.polled())
        # A hold on a linked issue bears on the PR too, as board controls read it.
        self.db.execute("INSERT OR IGNORE INTO issue_links VALUES(?,'issue:sample/project#13')",
                        (self.source.topic,))
        self.call("board", "hold", "issue:13", "WAIT")
        self.db.execute("UPDATE obligations SET closed='test' WHERE closed IS NULL")
        self.assertTrue(self.polled())

    def refuse(self, path, *, headers, reads=None):
        """Answer one read with GitHub's real refusal, parsed by the real client."""
        from aos.adapters.github import api

        reply = subprocess.CompletedProcess(
            [], 1, f"HTTP/2.0 403 x\r\n{headers}\r\n\r\n{{}}".encode(),
            b"gh: refused (HTTP 403)",
        )

        def client(url, *args, **kwargs):
            if path not in url:
                return (reads or self.client)(url, *args, **kwargs)
            with patch("subprocess.run", return_value=reply):
                return api(url, *args, **kwargs)

        self.adapter.client = client

    def test_rate_limit_in_an_optional_read_backs_off(self):
        self.own()
        self.client.data["pr"]["base"] = dict(ref="main", sha="b" * 40)
        behind = dict(base_commit=dict(sha="c" * 40), behind_by=1)

        def reads(url, *args, **kwargs):
            if "/compare/" in url:
                return behind
            if url.endswith("/required_status_checks"):
                return dict(strict=True)
            return self.client(url, *args, **kwargs)

        for path in ("graphql", "/compare/", "/required_status_checks"):
            with self.subTest(path=path):
                self.db.execute("UPDATE sources SET due=0")
                self.db.execute("UPDATE feeds SET cursor=NULL")
                self.refuse(path, headers="Retry-After: 120", reads=reads)
                with self.assertRaises(APIError):
                    poll.refresh(self.host.store, self.source.key, self.adapter)
                until = polling.limited(self.host.store.root)
                self.assertAlmostEqual(until, time.time() + 120, delta=10)
                self.assertEqual(self.one("SELECT due FROM sources"), until)
                polling.path(self.host.store.root).unlink()

                # An ordinary refusal of the same read still falls back.
                self.db.execute("UPDATE sources SET due=0")
                self.refuse(path, headers="X-Ratelimit-Remaining: 4000", reads=reads)
                self.assertTrue(poll.refresh(self.host.store, self.source.key, self.adapter))
                self.assertIsNone(polling.limited(self.host.store.root))

    def test_rate_limit_with_a_bogus_reset_recovers(self):
        self.own()
        headers = "X-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: %d" % (time.time() + 365 * 86400)
        self.refuse("repos/", headers=headers)
        with self.assertRaises(APIError):
            poll.refresh(self.host.store, self.source.key, self.adapter)
        until = polling.limited(self.host.store.root)
        self.assertLessEqual(until, time.time() + polling.LIMIT_SECONDS)
        self.assertEqual(self.one("SELECT due FROM sources"), until)
        (segment,) = (self.host.store.root / "logs").glob("poll-*.jsonl")
        self.assertEqual(json.loads(segment.read_text())["error"], polling.notice(until))
        self.adapter.client = self.client
        with patch("time.time", return_value=until + 1):
            self.assertTrue(poll.refresh(self.host.store, self.source.key, self.adapter))

    def test_rate_limit_file_is_replaced_whole(self):
        root = self.host.store.root
        first, started = polling.limit(root, time.time() + 100)
        self.assertTrue(started)
        seen = []
        dump = json.dump

        def read_midway(data, file):
            seen.append(polling.limited(root))
            dump(data, file)

        with patch("json.dump", read_midway):
            second, started = polling.limit(root, time.time() + 200)
        self.assertFalse(started)
        self.assertEqual(seen, [first])
        self.assertEqual(polling.limited(root), second)
        self.assertEqual(polling.path(root).stat().st_mode & 0o777, 0o600)

    def test_rate_limit_backs_off_every_poll_until_the_reset(self):
        from aos.adapters.github import api

        self.own()
        self.call("inbox", "follow", "issue:13", "--until", "closed")
        issue = topics.source(self.host.layers, "issue:sample/project#13")
        now = time.time()
        cases = (
            ("403", "X-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: %d" % (now + 900),
             "API rate limit exceeded for user ID 1.", 900),
            ("403", "Retry-After: 120\r\nX-Ratelimit-Remaining: 4000",
             "You have exceeded a secondary rate limit.", 120),
            ("429", "X-Ratelimit-Remaining: 4000", "slow down", 60),
        )
        logs = self.host.store.root / "logs"
        for status, headers, message, delay in cases:
            with self.subTest(status=status, message=message):
                reply = subprocess.CompletedProcess(
                    [], 1, f"HTTP/2.0 {status} x\r\n{headers}\r\n\r\n{{}}".encode(),
                    f"gh: {message} (HTTP {status})".encode(),
                )
                for path in logs.glob("poll-*.jsonl"):
                    path.unlink()
                self.db.execute("UPDATE sources SET due=0")
                # The resumed poll below ran on a later clock.
                self.db.execute("UPDATE feeds SET cursor=NULL")
                self.adapter.client = self.host.providers["github-issues"].client = api
                with patch("subprocess.run", return_value=reply) as run, self.assertRaises(APIError):
                    poll.refresh(self.host.store, self.source.key, self.adapter)
                self.assertIn("--include", run.call_args.args[0])
                until = polling.limited(self.host.store.root)
                self.assertAlmostEqual(until, now + delay, delta=5)
                self.assertEqual(self.one("SELECT max(failures) FROM feeds"), 0)

                with patch("subprocess.run") as run:
                    for source in (self.source, issue):
                        self.assertIsNone(poll.refresh(
                            self.host.store, source.key, self.host.providers[source.provider]))
                    self.assertFalse(self.polled())
                run.assert_not_called()
                (segment,) = logs.glob("poll-*.jsonl")
                self.assertEqual(
                    [json.loads(x)["error"] for x in segment.read_text().splitlines()],
                    [polling.notice(until)],
                )
                self.assertIn(polling.notice(until), self.call("report", "pr:12"))
                self.assertIn(polling.notice(until), self.call("inbox"))

                with patch("time.time", return_value=until + 1):
                    self.assertIsNone(polling.limited(self.host.store.root))
                    self.assertTrue(self.polled())
                    self.adapter.client = self.client
                    self.assertTrue(poll.refresh(self.host.store, self.source.key, self.adapter))
                polling.path(self.host.store.root).unlink()

    def test_refusal_without_a_rate_limit_mark_does_not_back_off(self):
        from aos.adapters.github import rate_limit

        head = b"HTTP/2.0 403\nX-Ratelimit-Remaining: 4000\nX-Ratelimit-Reset: 99"
        self.assertIsNone(rate_limit("403", head, b"Resource not accessible", 0))
        self.assertIsNone(rate_limit("404", b"Retry-After: 5", b"", 0))

    def scan_issue(self):
        source = topics.source(self.host.layers, "issue:sample/project#13")
        poll.refresh(self.host.store, source.key, self.host.providers[source.provider], interval=0)


    def test_report_roles_and_coverage(self):
        self.own()
        self.scan()
        key = self.call("board", "assign", "pr:12", "--role", "security-reviewer", "--lane", "x").split()[2]
        self.assertIn("security-reviewer · missing · assignment " + key + " pending", self.call("report", "pr:12"))
        self.call("seat", "start", "security-reviewer", "--assignment", key, actor=2)
        roles = self.host.layers["runtime"]["roles"]
        roles["reviewer"] = {"account": "sample"}
        self.client.data["reviews"][0]["state"] = "APPROVED"
        poll.refresh(self.host.store, self.source.key, self.adapter, interval=0)
        report = self.call("report", "pr:12")
        self.assertIn("GitHub reviews may be missing", report)
        self.assertIn("Checks may be missing · feed scanning", report)
        self.scan()
        report = self.call("report", "pr:12")
        self.assertIn("security-reviewer · missing · assignment " + key + " claimed", report)
        self.assertIn("reviewer · sample · approved", report)
        self.assertIn("Missing independent review evidence", report)
        self.assertNotIn("\nreviewer · missing", report)
        roles["owner"] = {"account": "Sample"}
        self.assertIn("account shared by owner, reviewer", self.call("report", "pr:12"))
        del roles["owner"]
        self.db.execute("UPDATE topics SET head=? WHERE id LIKE 'pr:%'", ("b" * 40,))
        report = self.call("report", "pr:12")
        self.assertIn("reviewer · sample · approved at " + "a" * 40 + " · historical", report)
        self.assertIn("\nreviewer · missing", report)

    def test_security_approval_and_missing_reviews(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.own()
        key = self.call("board", "assign", "pr:12", "--role", "security-reviewer").split()[2]
        self.call("seat", "start", "security-reviewer", "--assignment", key, actor=2)
        self.scan()
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "APPROVED · 301")):
            self.call("pr", "approve", "12", actor=2)
        approved = self.call("report", "pr:12")
        self.assertNotIn("\nreviewer · missing", approved)
        self.assertIn("\nreviewer · missing", self.call("report", "pr:12", structured=True))
        self.assertNotIn("Missing independent review evidence", self.merge_preview())
        policy = self.host.layers["project"]["review"]
        policy["required"] = 2
        self.assertIn("Review evidence 1/2 reviewers", self.call("report", "pr:12"))
        policy["required"] = 1
        key = self.call("board", "assign", "pr:12", "--role", "reviewer").split()[2]
        assigned = self.call("report", "pr:12")
        self.assertIn("reviewer · missing · assignment " + key + " pending", assigned)
        self.db.execute("UPDATE topics SET head=? WHERE id LIKE 'pr:%'", ("b" * 40,))
        old = self.call("report", "pr:12")
        self.assertIn("approved at " + "a" * 40 + " · historical", old)
        self.assertIn("Missing review evidence", old)

    def test_comment_sign_off_leaves_no_reviewer_missing(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.own()
        key = self.call("board", "assign", "pr:12", "--role", "security-reviewer").split()[2]
        self.call("seat", "start", "security-reviewer", "--assignment", key, actor=2)
        self.scan()
        self.assertIn("\nreviewer · missing", self.call("report", "pr:12"))
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "COMMENTED · 301")):
            self.call("pr", "review", "12", "--approve-comment", "--body", "Checked", actor=2)
        report = self.call("report", "pr:12")
        self.assertIn("approved-comment", report)
        self.assertIn("no native approval", report)
        self.assertNotIn("\nreviewer · missing", report)
        self.host.layers["project"]["review"]["required"] = 2
        self.assertIn("\nreviewer · missing", self.call("report", "pr:12"))

    def test_report_latest_role_and_status_publisher(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.own()
        key = self.call("board", "assign", "pr:12", "--role", "security-reviewer").split()[2]
        self.call("seat", "start", "security-reviewer", "--assignment", key, actor=2)
        self.scan()
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "APPROVED · 301")):
            self.call("pr", "approve", "12", actor=2)
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "success · 42")):
            self.call("pr", "tests", "publish", "12", "--context", "unit", "--state", "success", actor=1)
        self.client.data["statuses"] = [dict(id=42, context="unit", state="success",
                                            updated_at=iso(time.time() - 15))]
        self.client.data["reviews"].append(dict(self.client.data["reviews"][0], id=303,
                                               commit_id="b" * 40, state="APPROVED"))
        self.scan()
        text = self.call("report", "pr:12")
        self.assertNotIn("security-reviewer · missing", text)
        self.assertIn("security-reviewer · @", text)
        self.assertNotIn("approved at " + "b" * 40, text)
        self.assertIn("status · unit · success · base unknown · published by @", text)
        self.client.data["statuses"][0]["id"] = 43
        self.scan()
        self.assertNotIn("published by @", self.call("report", "pr:12"))

    def broker_poll(self, records):
        from aos.adapters import test_evidence

        self.own()
        body = test_evidence.render(records, self.source.repo, 12)
        row = dict(self.client.rows()[0], user=dict(login="Sample"), body=body,
                   html_url="https://example.invalid/evidence")
        self.client.save([row])
        status = dict(id=42, context="test-broker/unit", state="success",
                      creator=dict(login="sample"), updated_at=row["updated_at"],
                      description=test_evidence.description(records[0]))
        self.client.data["statuses"] = [status, dict(status, id=43, context="aos/manual")]
        self.scan()
        return status

    def broker_record(self, n, head="a", result="passed"):
        at = f"2026-12-20T09:24:0{n}Z"
        return dict(suite="unit", run=f"L-{n}", head=head * 40, tree="c" * 40,
                    started=at, completed=at, environment="remote", result=result,
                    total=1234, passed=1234, failed=0, skipped=0)

    def test_evidence_labels_and_no_mail(self):
        status = self.broker_poll([self.broker_record(1)])
        self.assertEqual(self.one("SELECT count(*) FROM facts WHERE kind='evidence' AND subject IS NULL"), 1)
        self.assertEqual(self.one("SELECT count(*) FROM mail WHERE visibility='import'"), 0)
        for text in (self.call("report", "pr:12"), self.call("pr", "tests", "12")):
            self.assertIn("status · test-broker/unit · success · verified · run L-1 · remote · 1,234 passed", text)
            self.assertIn("status · aos/manual · success · manual · not verified", text)
        for creator, description in (("other", status["description"]), ("sample", "passed · run L-10")):
            status.update(creator=dict(login=creator), description=description)
            self.scan()
            self.assertIn("unit · success · unconfirmed", self.call("report", "pr:12"))

    def test_deleted_evidence(self):
        self.broker_poll([self.broker_record(1)])
        self.assertIn("unit · success · verified", self.call("report", "pr:12"))
        self.client.save([])
        self.db.execute("UPDATE feeds SET cursor=NULL")
        self.scan()
        text = self.call("pr", "tests", "12")
        self.assertIn("unit · success · unconfirmed", text)
        self.assertNotIn("History · unit", text)

    def test_evidence_newest_result(self):
        self.broker_poll([self.broker_record(1), self.broker_record(2, result="failed")])
        self.assertIn("unit · success · unconfirmed", self.call("report", "pr:12"))

    def test_evidence_malformed(self):
        self.broker_poll([self.broker_record(1)])
        row = self.client.rows()[0]
        row["body"] = row["body"].splitlines()[0]
        self.client.save([row])
        self.scan()
        self.assertTrue(json.loads(self.one("SELECT details FROM facts WHERE kind='evidence'"))["malformed"])
        self.assertIn("unit · success · unconfirmed", self.call("report", "pr:12"))

    def test_evidence_history(self):
        self.broker_poll([self.broker_record(4), self.broker_record(1), self.broker_record(3, "b"),
                          self.broker_record(2), dict(self.broker_record(1), suite="lint")])
        self.assertNotIn("History · unit", self.call("report", "pr:12"))
        text = self.call("pr", "tests", "12")
        lines = [line for line in text.splitlines() if line.startswith("History · unit")]
        self.assertEqual([line.split("run ")[1].split()[0] for line in lines], ["L-4", "L-3", "L-2"])
        self.assertIn("current", lines[0])
        self.assertIn("b" * 40, lines[1])
        self.assertIn("History · lint", text)

    def test_check_metadata_and_status(self):
        self.own()
        url = "https://github.com/sample/project/actions/runs/123/job/456"
        check = dict(id=42, name="unit", conclusion="success", head_sha="a" * 40,
                     details_url=url, app={"slug": "github-actions"},
                     pull_requests=[dict(number=12, base={"sha": "c" * 40})])
        self.client.data["checks"]["check_runs"] = [check]
        self.client.data["statuses"] = [dict(id=42, context="lint", state="success",
                                            updated_at=iso(time.time() - 15), target_url="https://ci")]
        self.scan()
        report = self.call("report", "pr:12")
        for label in ("app=github-actions", "run=123", "job=456", "base at run " + "c" * 40,
                      url, "status · lint · success · base unknown · https://ci", "Checks · 2/2 passing"):
            self.assertIn(label, report)
        self.assertNotIn("partial", report)
        self.call("inbox", "follow", "pr:12", "--until", "green")
        check["html_url"] = "https://ci/new"
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions WHERE condition='green'"), 1)

    def endpoint_time(self):
        # GitHub timestamps have second precision. Put existing work before that second.
        self.db.execute("UPDATE assignments SET created=?", (time.time() - 60,))
        return iso(time.time() - 15)

    def test_closing_cap(self):
        from aos.adapters.github import closing_references

        cursors = []

        def get(path, method, data, **kwargs):
            cursors.append(data["variables"]["after"])
            nodes = [dict(number=i, repository=dict(nameWithOwner="A/B"))
                     for i in range(100*len(cursors), 100*len(cursors)+100)]
            info = dict(hasNextPage=True, endCursor=str(len(cursors)))
            refs = dict(nodes=nodes, totalCount=301, pageInfo=info)
            return dict(data=dict(repository=dict(databaseId=101, defaultBranchRef=dict(name="main"),
                                                  pullRequest=dict(closingIssuesReferences=refs))))

        facts = closing_references(get, self.source)
        self.assertEqual(cursors, [None, "1", "2"])
        self.assertFalse(facts["closing_complete"])
        self.assertEqual(len(facts["closing"]), 300)

    def test_closing_sets(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.call("pr", "link-issues", "12", "4", "8")
        self.call("issue", "claim", "8")
        self.call("issue", "claim", "9")
        self.host.layers["project"]["boards"]["lib"] = dict(repo="sample/lib", repo_id=202)
        self.client.refs = [("Sample/Project", 4), ("sample/project", 9),
                            ("sample/lib", 2), ("outside/lib", 1)]
        self.scan()
        self.scan()
        self.assertEqual(self.client.calls.count("graphql"), 1)
        pr = self.source.topic
        text = self.call("report", pr)
        self.assertIn("Reviews at head", text)
        self.assertIn("Tests at head", text)
        _, preview = self.host.dispatch(["pr", "merge", pr], instance=self.people[0], dry_run=True)
        for result in (text, str(preview)):
            self.assertIn("#9 · closing · not linked", result)
            self.assertIn("#8 · linked · not closing", result)
            self.assertIn("gh issue view 1 --repo outside/lib", result)
        reads = []

        def observe(source, deadline, repositories):
            reads.append((source.repo_id, int(source.number)))
            return ("open", None) if int(source.number) == 8 else ("closed", time.time())

        with (patch.object(self.host.providers["github-issues"], "issue_state", observe),
              patch("aos.host.actions.time.sleep"),
              patch.object(Sender, "push", return_value=Outcome("confirmed", "merged"))):
            receipt, warnings = self.host.dispatch(["pr", "merge", pr], instance=self.people[0])
        self.assertIn((202, 2), reads)
        self.assertNotIn(1, [n for _, n in reads])
        self.assertEqual(receipt["issues"]["issue:sample/project#9"], "closed")
        self.assertIn("issue:sample/project#9", receipt["closing"])
        self.assertIn("still open (expected)", str(warnings))
        self.assertNotIn("HOLDS nothing", warnings)
        self.assertEqual(self.one("SELECT count(*) FROM assignments WHERE status='claimed'"), 2)

    def test_closing_unknown_and_target(self):
        self.own()
        self.client.refs = None
        self.scan()
        self.assertIsNone(json.loads(self.one("SELECT details FROM facts WHERE kind='state'"))["closing"])
        self.assertIn("gh pr view 12 --repo sample/project --json closingIssuesReferences",
                      self.call("report", "pr:12"))
        self.client.refs = [("sample/project", 13)]
        self.client.data["pr"]["base"]["ref"] = "dev"
        self.client.data["pr"]["updated_at"] = iso(time.time()-1)
        self.scan()
        _, preview = self.host.dispatch(["pr", "merge", "12"], instance=self.people[0], dry_run=True)
        self.assertIn("Target dev is not the default branch main", str(preview))
        text = self.call("report", "pr:12")
        self.assertIn("Issues · closing references complete", text)
        self.assertNotIn("closing_complete=", text)
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        with (patch.object(Sender, "push", return_value=Outcome("confirmed", "merged")),
              patch.object(self.host.providers["github-issues"], "issue_state",
                           return_value=("open", None)) as read):
            receipt, warnings = self.host.dispatch(["pr", "merge", "12"], instance=self.people[0])
        self.assertEqual(read.call_count, 1)
        self.assertIn("not expected to close", str(warnings))
        self.assertEqual(receipt["closing"], ["issue:sample/project#13"])

    def conditional_scan(self, source, cursor, counted):
        from aos.adapters.github import digest

        charged = []
        self.client.calls.clear()
        self.client.skew = 0

        def get(url, *args, **kwargs):
            if "/compare/" in url:
                self.client.calls.append(url)
                result = dict(behind_by=0, base_commit=self.client.data["pr"]["base"])
            else:
                result = self.client(url, *args, **kwargs)
            tag = 'W/"' + digest(json.dumps((url, result)).encode()) + '"'
            if "response" in kwargs:
                kwargs["response"]["etag"] = tag
            if kwargs.get("headers") == ("If-None-Match: " + tag,):
                return None
            charged.append(url)
            return result

        self.adapter.client = get
        items = []
        for _ in range(12):
            page = self.adapter.pull(source, cursor)
            self.assertIsNotNone(page.clock)
            items.extend(page.items)
            cursor = json.loads(json.dumps(page.cursor))
            if page.coverage != "scanning":
                break
        self.assertEqual(page.coverage, "complete")
        self.assertEqual(len(charged), counted, charged)
        return cursor, {item.object: item for item in items}

    def test_issue_poll_budget(self):
        source = topics.source(self.host.layers, "issue:sample/project#13")
        cursor, _ = self.conditional_scan(source, {}, 3)
        with patch("time.time", return_value=time.time() + 60):
            cursor, items = self.conditional_scan(source, cursor, 0)
            self.assertIn("state", items)
            self.assertEqual(len(self.client.calls), 2)
            rows = self.client.rows()
            rows.append(dict(rows[0], id=201, body="new"))
            for body in ("new", "edited"):
                rows[-1]["body"] = body
                self.client.save(rows)
                cursor, items = self.conditional_scan(source, cursor, 1)
                self.assertEqual(items["comment:201"].body, body)
            self.client.save(rows[:-1])
            cursor, _ = self.conditional_scan(source, cursor, 1)
            cursor["validators"]["state"]["etag"] = '"bad"\r\nInjected: value'
            cursor, _ = self.conditional_scan(source, cursor, 1)
            cursor.pop("validators")
            cursor, _ = self.conditional_scan(source, cursor, 3)
        with patch("time.time", return_value=time.time() + 3700):
            self.conditional_scan(source, cursor, 3)
            self.client.data["repository"]["id"] = 999
            with self.assertRaisesRegex(APIError, "identity"):
                self.adapter.pull(source, cursor)

    def test_poll_cursor_budget_and_comment_overlap(self):
        source = topics.source(self.host.layers, "issue:sample/project#13")
        cursor, _ = self.conditional_scan(source, {}, 3)
        with patch("time.time", return_value=time.time() + 300):
            cursor, _ = self.conditional_scan(source, cursor, 0)
            row = self.client.rows()[0]
            self.client.save([dict(row, id=i) for i in range(24)] +
                             [dict(row, id=25, updated_at=iso(time.time()))])
            cursor, items = self.conditional_scan(source, cursor, 2)
            self.assertEqual(set(items), {"state", "comment:25"})
            self.assertIn("since=", self.client.calls[-1])
        with patch("time.time", return_value=time.time() + 360):
            cursor, _ = self.conditional_scan(source, cursor, 0)
            self.client.data["issue"]["labels"] = [dict(name="x" * 50) for _ in range(150)]
            cursor, _ = self.conditional_scan(source, cursor, 1)
            self.assertLess(len(json.dumps(cursor)), 8192)
            self.conditional_scan(source, cursor, 1)

    def test_pr_poll_budget(self):
        cursor, _ = self.conditional_scan(self.source, {}, 7)
        cursor, _ = self.conditional_scan(self.source, cursor, 0)
        self.assertEqual(len(self.client.calls), 8)
        data = self.client.data
        data["reviews"].append(dict(data["reviews"][0], id=301))
        cursor, items = self.conditional_scan(self.source, cursor, 1)
        self.assertIn("review:301", items)
        data["checks"]["check_runs"].append(dict(id=42, name="unit", conclusion="success"))
        cursor, items = self.conditional_scan(self.source, cursor, 1)
        self.assertEqual(items["check:42"].facts["state"], "success")
        data["statuses"] = [dict(id=43, context="lint", state="failure", updated_at=iso(time.time()))]
        cursor, items = self.conditional_scan(self.source, cursor, 1)
        self.assertIn("status:43", items)
        data["pr"]["mergeable"] = False
        cursor, items = self.conditional_scan(self.source, cursor, 1)
        self.assertFalse(items["state"].facts["mergeable"])
        data["pr"]["head"]["sha"] = "c" * 40
        cursor, items = self.conditional_scan(self.source, cursor, 4)
        self.assertEqual(items["state"].facts["head"], "c" * 40)
        data["pr"]["base"]["sha"] = "d" * 40
        cursor, items = self.conditional_scan(self.source, cursor, 2)
        self.assertEqual(items["state"].facts["base_sha"], "d" * 40)
        cursor, _ = self.conditional_scan(self.source, cursor, 0)
        first = self.adapter.pull(self.source, cursor)
        second = self.adapter.pull(self.source, first.cursor)
        data["pr"]["head"]["sha"] = "e" * 40
        moved = self.adapter.pull(self.source, second.cursor)
        self.assertEqual(moved.cursor["head"], "e" * 40)
        self.assertEqual(moved.cursor["collection"], "checks")
        self.assertIn("/reviews?", self.client.calls[-3])

    def test_conditional_pages_and_cutoff(self):
        data = self.client.data
        data["reviews"] = [dict(data["reviews"][0], id=i) for i in range(25)]
        cursor, _ = self.conditional_scan(self.source, {}, 8)
        cursor, _ = self.conditional_scan(self.source, cursor, 0)
        data["reviews"][-1]["state"] = "APPROVED"
        cursor, items = self.conditional_scan(self.source, cursor, 1)
        self.assertEqual(items["review:24"].facts["state"], "APPROVED")
        data["checks"]["check_runs"].append(dict(
            id=42, name="unit", conclusion="success", completed_at=iso(time.time() + 15)))
        cursor, items = self.conditional_scan(self.source, cursor, 1)
        self.assertNotIn("check:42", items)
        with patch("time.time", return_value=time.time() + 60):
            cursor, items = self.conditional_scan(self.source, cursor, 1)
            self.assertIn("check:42", items)

    def test_poll_etag_headers(self):
        from aos.adapters.github import api

        response = {}
        reply = subprocess.CompletedProcess([], 0, b'HTTP/2 200 OK\r\nETag: W/"abc"\r\n\r\n{}', b"")
        with patch("subprocess.run", return_value=reply):
            api("pulls/12", response=response)
        self.assertEqual(response["etag"], 'W/"abc"')

    def test_ties_movement_invalid_cursor_and_overlap(self):
        row = self.client.rows()[0]
        rows = [dict(row, id=i) for i in range(26)]
        self.client.save(rows)
        first = self.adapter.pull(self.source)
        self.assertEqual(first.coverage, "scanning")
        second = self.adapter.pull(self.source, first.cursor)
        self.assertEqual(len(set(x.object for x in first.items + second.items)), 27)
        self.assertEqual(first.cursor["upper"], second.cursor["upper"])
        self.client.save(rows[1:])
        self.assertIn("moved", self.adapter.pull(self.source, first.cursor).error)
        for invalid in ({"page": 0}, ["x"], dict(first.cursor, through="bad")):
            self.assertNotIn("anchor", self.adapter.pull(self.source, invalid).cursor)
        self.client.save([])
        cur = self.adapter.pull(self.source)
        while cur.coverage == "scanning":
            cur = self.adapter.pull(self.source, cur.cursor)
        self.assertEqual(cur.coverage, "complete")
        self.adapter.pull(self.source, cur.cursor)
        self.assertIn("since=", [url for url in self.client.calls if url != "graphql"][-1])
        self.adapter.pull(self.source, dict(cur.cursor, reconciled=time.time() - 3700))
        self.assertNotIn("since=", [url for url in self.client.calls if url != "graphql"][-1])

    def test_shared_topics_and_recorded_facts(self):
        self.own()
        self.call(
            "inbox", "follow", "pr:12", "--board", "other", "--until", "merged", actor=1
        )
        self.assertEqual(self.one("SELECT count(*) FROM feeds"), 1)
        self.assertEqual(self.one("SELECT count(*) FROM topic_links"), 2)
        self.client.data["checks"]["check_runs"] = [
            dict(id=9, name="build", conclusion="success", head_sha="a" * 40)
        ]
        self.scan()
        self.scan()
        self.assertEqual(
            self.one("SELECT count(*) FROM mail WHERE visibility='import'"), 1
        )
        self.assertEqual(
            self.one("SELECT count(*) FROM obligation_reasons WHERE closure='reply'"), 1
        )
        self.assertFalse(self.one("SELECT count(*) FROM outbox"))
        for address in (
            "pr:12",
            "lane:x",
            "board:main",
            self.one("SELECT alias FROM seats WHERE role='owner'"),
        ):
            report = self.call("report", address)
            self.assertIn("AOS smoke question", report)
            self.assertIn("open work, no waiter", report)
        for term in (
            "head=" + "a" * 40,
            "target=main",
            "mergeable=True",
            "COMMENTED",
            "build",
            "success",
            "coverage complete",
        ):
            self.assertIn(term, self.call("report", "pr:12"))
        project = self.host.layers["project"]
        self.assertNotEqual(topics.resolve(project, "issue:12"), self.source.topic)
        project["boards"]["third"] = {"repo": "other/project", "repo_id": 202}
        with self.assertRaisesRegex(Failure, "AMBIGUOUS"):
            self.call("report", "pr:12")
        self.assertIn("COMMENTED", self.call("report", self.source.topic))

    def test_inbox_feed_health_tracks_only_follows_and_current_claims(self):
        def header(actor):
            return self.call("inbox", actor=actor).splitlines()[0]

        self.own()
        self.call("inbox", "follow", "issue:13", "--until", "closed", actor=2)
        self.db.execute(
            "UPDATE feeds SET error='down' WHERE topic=?", (self.source.topic,)
        )
        self.assertIn("source unknown", header(0))
        self.assertIn("source down", header(1))
        self.assertIn("source unknown", header(2))
        self.db.execute("UPDATE feeds SET error=NULL")
        self.db.execute("UPDATE sources SET cursor=1 WHERE id=?", (self.source.key,))
        self.assertIn("source stale", header(1))
        self.assertIn("source unknown", header(2))
        self.call("board", "complete", self.one("SELECT id FROM assignments"))
        self.call("inbox", "unfollow", "issue:13", actor=2)
        self.assertIn("source unknown", header(1))
        self.assertIn("source unknown", header(2))

    def test_detached_poll_redacts_failure_and_recovers_before_scan_finishes(self):
        from aos.host.duties import Duties

        self.own()
        gh = self.tmp / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            "echo 'gh: forbidden https://login:private@example.invalid/path?key=secret "
            "name:private@example.invalid ghp_private github_pat_private Authorization: Bearer private GH_TOKEN=private' >&2\n"
            "echo 'second line private (HTTP 403)' >&2\n"
            "exit 9\n"
        )
        gh.chmod(0o700)
        duties = Duties(self.host)
        self.db.execute(
            "UPDATE maintenance SET swept=?,backed=?", (time.time(), time.time())
        )
        with patch.dict(os.environ, PATH=str(self.tmp)):
            duties.turn()
            child, _ = duties.active[self.source.key]
            self.assertNotEqual(child.wait(10), 0)
        error = self.one("SELECT error FROM feeds")
        self.assertIn("gh exit 9 · HTTP 403 · gh: forbidden", error)
        self.assertNotIn("private", error)
        self.assertNotIn("second line", error)
        self.assertNotIn("example.invalid", error)
        self.assertIn(error, self.call("report", "pr:12"))
        logs = self.host.store.root / "logs"
        (segment,) = logs.glob("poll-*.jsonl")
        entry = json.loads(segment.read_text())
        self.assertEqual(entry["error"], error)
        self.assertEqual(entry["topic"], self.source.topic)
        self.assertEqual(segment.stat().st_mode & 0o777, 0o600)
        with patch("time.time", return_value=entry["at"] + 3600):
            poll.log_failure(self.host.store.root, self.source.topic, error)
        self.assertEqual(len(list(logs.glob("poll-*.jsonl"))), 2)
        self.assertEqual(self.one("SELECT complete FROM sources"), 0)
        self.db.execute("UPDATE sources SET due=0")
        page = poll.refresh(self.host.store, self.source.key, self.adapter, interval=0)
        self.assertEqual(page.coverage, "scanning")
        self.assertIsNone(self.one("SELECT error FROM feeds"))
        self.assertEqual(self.one("SELECT failures FROM feeds"), 0)
        self.assertEqual(self.one("SELECT complete FROM sources"), 0)
        self.assertNotIn("source-down", self.call("report", "pr:12"))
        self.assertEqual(self.scan().coverage, "complete")
        self.assertEqual(self.one("SELECT complete FROM sources"), 4)
        self.assertIn("source complete", self.call("inbox", actor=1))
        self.client.data["pr"].update(
            merged=True, state="closed", updated_at=iso(time.time() - 1)
        )
        self.assertEqual(self.scan().coverage, "complete")
        self.assertIn("last complete 8", self.call("report", "pr:12"))

    def test_conditional_not_modified_with_nonzero_gh_exit(self):
        import subprocess

        from aos.adapters.github import api

        for stdout in (b"HTTP/2.0 304 Not Modified\r\n\r\n", b""):
            reply = subprocess.CompletedProcess(
                [], 1, stdout, b"gh: HTTP 304: Not Modified"
            )
            with patch("subprocess.run", return_value=reply):
                self.assertIsNone(api("pulls/12", headers=("If-Modified-Since: date",)))

    def test_issue_poll_failure_records_only_code_and_scrubbed_message(self):
        self.call("inbox", "follow", "issue:13", "--until", "closed")
        source = topics.source(self.host.layers, "issue:sample/project#13")
        adapter = self.host.providers[source.provider]
        failure = Failure(
            "UNAVAILABLE", message="issue lookup failed ghp_private\nbody", extra="hidden"
        )
        with (
            patch.object(adapter, "pull", side_effect=failure),
            self.assertRaises(Failure) as caught,
        ):
            poll.refresh(self.host.store, source.key, adapter)
        self.assertIs(caught.exception, failure)
        error = self.one("SELECT error FROM feeds")
        self.assertEqual(
            error, "source unavailable · UNAVAILABLE · issue lookup failed [redacted]"
        )
        (segment,) = (self.host.store.root / "logs").glob("poll-*.jsonl")
        self.assertEqual(json.loads(segment.read_text())["error"], error)
        self.assertIn(error, self.call("report", "issue:13"))

        self.db.execute("UPDATE sources SET due=0")
        with (
            patch.object(adapter, "pull", side_effect=Failure("BUDGET", bound=32)),
            self.assertRaisesRegex(Failure, "BUDGET"),
        ):
            poll.refresh(self.host.store, source.key, adapter)
        self.assertEqual(self.one("SELECT error FROM feeds"), "source unavailable · BUDGET")

    def test_tracker_and_stale_or_down_coverage(self):
        self.client.data["issue"]["labels"] = [{"name": "triage"}]
        self.call("inbox", "follow", "issue:13", "--until", "closed")
        source = topics.source(self.host.layers, "issue:sample/project#13")
        self.assertEqual(source.provider, "github-issues")
        poll.refresh(
            self.host.store,
            source.key,
            self.host.providers[source.provider],
            interval=0,
        )
        self.db.execute("UPDATE feeds SET observed=1")
        self.assertIn("triage", self.call("report", "issue:13"))
        self.assertIn("stale", self.call("report", "issue:13"))
        before = self.one("SELECT cursor FROM feeds")
        with (
            patch.object(self.adapter, "pull", side_effect=APIError()),
            self.assertRaises(APIError),
        ):
            poll.refresh(self.host.store, source.key, self.adapter)
        self.assertEqual(self.one("SELECT cursor FROM feeds"), before)
        self.assertIn("source-down", self.call("report", "issue:13"))
        header = self.call("inbox").splitlines()[0]
        self.assertIn("source down", header)
        self.assertIn("last success", header)
        self.assertIn("aos report " + source.topic, header)

    def test_edit_delete_and_delayed_replay(self):
        self.own()
        self.scan()
        row = self.client.rows()[0]
        self.client.save([dict(row, body="Edited", updated_at=iso(time.time() - 1))])
        self.scan()
        self.client.save([row])
        self.scan()
        self.assertEqual(
            self.one("SELECT max(rev) FROM mail WHERE visibility='import'"), 2
        )
        self.assertIn("Edited", self.call("report", "pr:12"))
        self.client.save([])
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM facts WHERE deleted"), 0)
        self.db.execute("UPDATE feeds SET cursor=NULL")
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM facts WHERE deleted"), 1)
        self.assertNotIn("Edited", self.call("report", "pr:12"))

    def test_bot_configured_bot_and_outsider_news(self):
        self.own()
        row = self.client.rows()[0]
        self.client.save(
            [
                dict(row, user={"login": "ci", "type": "Bot"}),
                dict(row, id=201, user={"login": "service", "type": "User"}),
                dict(row, id=202, author_association="NONE"),
            ]
        )
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM facts WHERE kind='news'"), 3)
        self.assertEqual(self.one("SELECT count(*) FROM news"), 1)
        self.assertEqual(
            self.one("SELECT count(*) FROM mail WHERE visibility='import'"), 0
        )

    def test_unbound_mirror_after_rename_copy_and_foreign_marker(self):
        self.client.save([])
        path = self.tmp / "message"
        path.write_text("hello @sample and test@example.com")
        receipt = self.call(
            "inbox", "send", "pr:12", "My title", "--body-file", str(path)
        )
        self.assertIn("confirmed", receipt)
        row = self.client.rows()[0]
        body, stamp = unpack(row["body"])
        self.assertEqual(body, "My title\n\nhello @\u200bsample and test@example.com")
        self.assertTrue(stamp["seat_alias"].startswith("@seat-"))
        self.host.layers["alias"] = "newname"
        self.call("seat", "start", "owner")
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM facts WHERE kind='echo'"), 1)
        foreign = dict(stamp, machine_id="elsewhere", seat_alias="@remote-99")
        self.client.save(
            [row, dict(row, id=551), dict(row, id=552, body=body + marker(foreign))]
        )
        self.scan()
        self.assertEqual(
            self.one("SELECT count(*) FROM facts WHERE kind='ambiguous'"), 1
        )
        self.assertEqual(
            self.one("SELECT author FROM mail WHERE visibility='import'"),
            "remote:@remote-99/dev (sample)",
        )
        self.assertEqual(self.one("SELECT count(*) FROM outbox"), 1)
        self.assertEqual(
            self.adapter.inspect(sync.latest(self.db, stamp["operation"])).status,
            "uncertain",
        )

    def test_private_draft_limits_edits_and_inspection(self):
        self.client.save([])
        self.call("inbox", "send", "pr:12", "draft", "--local")
        with self.assertRaises(Failure):
            self.call("inbox", "send", "pr:12", "a" * 101)
        path = self.tmp / "oversized"
        path.write_bytes(b"x" * 65537)
        with self.assertRaises(Failure):
            self.call("inbox", "send", "pr:12", "Too big", "--body-file", str(path))
        self.assertEqual(self.one("SELECT count(*) FROM outbox"), 0)
        self.assertFalse(self.client.rows())
        msg = self.call("inbox", "send", "pr:12", "First").split()[0]
        self.call("inbox", "edit", msg, "After")
        self.assertEqual(len(self.client.rows()), 1)
        body, stamp = unpack(self.client.rows()[0]["body"])
        self.assertEqual(body, "After")
        attempt = sync.latest(self.db, stamp["operation"])
        self.assertEqual(self.adapter.inspect(attempt).status, "confirmed")
        self.assertEqual(self.adapter.push(attempt, b"x" * 65536, 2).status, "rejected")
        self.client.save([])
        self.assertEqual(self.adapter.inspect(attempt).status, "uncertain")

    def test_report_snapshot_provider_gaps_and_no_delivery(self):
        self.own()
        self.host.layers["project"]["account"] = ""
        self.call("inbox", "send", "pr:12", "needs account")
        op = self.one("SELECT id FROM outbox")
        other = self.enterContext(
            closing(sqlite3.connect(self.host.store.path, autocommit=True))
        )

        def advance(snapshot, req, providers):
            other.execute("UPDATE seats SET role='new' WHERE role='owner'")
            return ["concurrent"]

        def broken(*args):
            raise Failure("UNAVAILABLE")

        self.host.registry.section("pr", "writer", advance)
        owner = self.one("SELECT id FROM seats WHERE role='owner'")
        self.host.registry.section(
            "pr",
            "second",
            lambda snapshot, *args: ["second saw " + snapshot.role(owner)],
        )
        self.host.registry.section("pr", "optional", broken)
        self.host.registry.providers.pop("forge")
        self.ensure.reset_mock()
        self.ensure.side_effect = lambda store, *args: self.assertFalse(
            store.db.in_transaction
        )
        before = self.db.total_changes
        text = self.call("report", "pr:12")
        self.ensure.assert_called_once()
        for term in (
            "Unsynced backlog  1",
            "missing account",
            op,
            "missing forge",
            "Gap · optional",
            "concurrent",
            "second saw owner",
        ):
            self.assertIn(term, text)
        self.assertEqual(self.one("SELECT role FROM seats WHERE role='new'"), "new")
        self.assertEqual(self.db.total_changes, before)
        self.ensure.reset_mock()
        self.call("report", "pr:12", dry_run=True)
        self.ensure.assert_not_called()
        self.assertEqual(self.one("SELECT count(*) FROM attempts"), 0)
        self.assertNotIn("sync", self.host.registry.commands)
        self.assertIn("Report: aos report pr:<N>", self.call("pr", "--help"))

    def test_inspection_can_beat_sender_evidence(self):
        self.client.save([])
        self.call("inbox", "send", "pr:12", "Message")
        # Reset only the response evidence. The committed external effect stands.
        self.db.executescript("""DELETE FROM mirrors; DELETE FROM evidence;
        UPDATE attempts SET status='uncertain'; UPDATE outbox SET status='uncertain';""")
        self.call("seat", "start", "owner")
        self.host.layers["alias"] = "renamed"
        self.scan()
        self.assertEqual(self.one("SELECT status FROM outbox"), "confirmed")
        self.assertEqual(self.one("SELECT origin FROM evidence"), "inspection")
        self.assertEqual(self.one("SELECT count(*) FROM messages"), 1)
        self.assertEqual(len(self.client.rows()), 1)

    def test_tied_edit_is_verified_and_reply_is_public(self):
        self.own()
        self.scan()
        row = self.client.rows()[0]
        self.client.save([dict(row, body="Same timestamp")])
        self.scan()
        self.assertTrue(any("/issues/comments/200" in url for url in self.client.calls))
        self.assertEqual(
            self.one("SELECT max(rev) FROM mail WHERE visibility='import'"), 2
        )
        number = self.one(
            "SELECT number FROM messages m JOIN mail p ON m.id=p.subject WHERE visibility='import'"
        )
        self.call("inbox", "reply", f"m{number}@2", "Answer", actor=1)
        self.assertEqual(unpack(self.client.rows()[-1]["body"])[0], "Answer")
        self.assertEqual(
            self.one("SELECT count(*) FROM obligations WHERE closed='answered'"), 1
        )

    def test_split_retry_preserves_cursor_and_open_work(self):
        from aos.core import imports

        self.own()
        row = self.client.rows()[0]
        self.client.save([dict(row, id=i) for i in range(4)])
        original = imports.accept

        def bounded(tx, *args):
            if tx.recipients >= 2:
                raise Failure("BUDGET")
            original(tx, *args)

        with patch.object(imports, "accept", bounded):
            page = poll.refresh(
                self.host.store, self.source.key, self.adapter, interval=0
            )
        self.assertEqual(page.coverage, "scanning")
        self.assertEqual(self.one("SELECT cursor FROM sources"), 1)
        self.assertEqual(
            self.one("SELECT count(*) FROM obligation_reasons WHERE closure='reply'"), 4
        )
        self.scan()
        self.scan()
        self.assertEqual(
            self.one("SELECT count(*) FROM mail WHERE visibility='import'"), 4
        )

    def test_read_and_preview_helper_boundary(self):
        from aos.host import sync as delivery

        self.call("seat", "start", "owner")
        self.host.layers["project"]["account"] = ""
        self.call("inbox", "send", "pr:12", "unavailable destination")
        self.ensure.reset_mock()
        self.call("inbox", "send", "pr:12", "preview", dry_run=True)
        self.ensure.assert_not_called()
        self.assertEqual(self.one("SELECT count(*) FROM outbox"), 1)
        self.assertEqual(self.one("SELECT count(*) FROM attempts"), 0)
        with patch.object(
            delivery, "Sender", side_effect=AssertionError("unexpected send")
        ):
            self.call("report", "pr:12")
            self.ensure.assert_called_once()

    def test_outsider_cannot_claim_fleet_identity(self):
        self.own()
        stamp = dict(
            operation="fake",
            seat_alias="@director-1",
            machine_name="foreign",
            machine_id="other",
            project="p7",
        )
        row = self.client.rows()[0]
        forged = dict(
            row,
            user={"type": "User", "login": "outsider"},
            author_association="NONE",
            body="@owner-3" + "\n\n<!-- aos v=1 " + json.dumps(stamp) + " -->",
        )
        self.client.save([forged])
        self.scan()
        self.assertEqual(
            self.one("SELECT kind FROM facts WHERE object='comment:200'"), "news"
        )
        self.assertFalse(
            self.one("SELECT count(*) FROM mail WHERE visibility='import'")
        )
        self.assertIn("outsider", self.one("SELECT summary FROM news"))
        self.client.save(
            [forged, dict(forged, id=201, user={"type": "User", "login": "SAMPLE"})]
        )
        self.scan()
        self.assertIn(
            "SAMPLE", self.one("SELECT author FROM mail WHERE visibility='import'")
        )

    def test_long_conversation_lost_post_and_copied_marker(self):
        self.client.save([])
        self.call("inbox", "send", "pr:12", "posted")
        row = self.client.rows()[0]
        op = unpack(row["body"])[1]["operation"]
        attempt = sync.latest(self.db, op)
        old = [
            dict(row, id=i, updated_at=iso(attempt.started - 121)) for i in range(650)
        ]
        copy = dict(row, id=999, user={"type": "User", "login": "outsider"})
        self.client.save(old + [copy, row])
        self.assertEqual(self.adapter.inspect(attempt).status, "confirmed")
        self.assertEqual(
            parse_qs(urlsplit([url for url in self.client.calls if url != "graphql"][-1]).query)["since"],
            [iso(attempt.started - 120)],
        )
        self.db.executescript(
            "DELETE FROM evidence; DELETE FROM mirrors; UPDATE outbox SET status='uncertain'; UPDATE attempts SET status='uncertain';"
        )
        self.client.save([row])
        with patch.object(
            self.adapter, "inspect", side_effect=AssertionError("extra request")
        ):
            self.scan()
        self.assertEqual(self.one("SELECT status FROM outbox"), "confirmed")

    def test_mixed_checks_never_decide_verdict(self):
        # Freeze the snapshot bound across all pages. Keep the process clock live.
        self.enterContext(patch("time.time", return_value=time.time()))
        self.own()
        for actor, condition in enumerate(("green", "approved")):
            self.call("inbox", "follow", "pr:12", "--until", condition, actor=actor)
        self.client.data["reviews"][0]["state"] = "APPROVED"
        self.client.data["checks"]["check_runs"] = [
            dict(id=i, name=name, head_sha=head, conclusion=result)
            for i, (name, result, head) in enumerate(
                (
                    ("unit", "success", "a" * 40),
                    ("integration", "failure", "a" * 40),
                    ("obsolete", "success", "b" * 40),
                )
            )
        ]
        self.scan()
        self.assertEqual(
            self.one("SELECT verdict FROM topics WHERE id LIKE 'pr:%'"), "open"
        )
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions"), 1)
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "green")
        self.assertIn("approved", self.call("inbox", actor=1))
        self.assertIn("Failed check integration at head", self.call("report", "pr:12"))
        self.client.data["checks"]["check_runs"][1]["conclusion"] = "success"
        self.scan()
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))
        self.assertIn("green", self.call("inbox"))
        self.call("inbox", "follow", "pr:12", "--until", "green")
        self.scan()
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "green")
        text = self.call("report", "pr:12")
        for label in ("integration", "unit", "APPROVED"):
            self.assertIn(label, text)
        self.assertNotIn("obsolete", text)
        self.assertNotIn("Gap ·", text)
        self.host.registry.section("pr", "bug", lambda *args: 1 / 0)
        with self.assertRaises(ZeroDivisionError):
            self.call("report", "pr:12")

    def test_anchor_overlap_restart_and_head_change(self):
        self.own()
        cur = self.scan().cursor
        row = self.client.rows()[0]
        rows = [dict(row, id=i) for i in range(25)]
        self.client.save(
            [dict(row, id=101, updated_at=iso(cur["through"] - 130))] + rows
        )
        first = self.adapter.pull(self.source, cur)
        self.assertNotIn("comment:101", [r.object for r in first.items])
        self.assertNotIn("sort=", [url for url in self.client.calls if url != "graphql"][-1])
        rows[0]["reactions"] = {"total_count": 1}
        self.client.save(rows)
        self.client.conditional = True
        second = self.adapter.pull(self.source, first.cursor)
        self.assertFalse(second.error)
        self.assertEqual(second.cursor["collection"], "reviews")
        self.client.conditional = False
        self.client.data["pr"]["head"]["sha"] = "c" * 40
        moved = self.adapter.pull(self.source, dict(second.cursor, collection="checks"))
        self.assertIn("/reviews?", [url for url in self.client.calls if url != "graphql"][-1])
        self.assertEqual(moved.cursor["head"], "c" * 40)
        self.client.save(rows[1:])
        self.db.execute("UPDATE feeds SET cursor=?", (json.dumps(first.cursor),))
        restart = poll.refresh(
            self.host.store, self.source.key, self.adapter, interval=0
        )
        self.assertIn("moved", restart.error)
        for field in ("through", "reconciled"):
            self.assertEqual(restart.cursor[field], cur[field])
        self.assertNotIn("source-down", self.call("report", "pr:12"))

    def test_lease_limits_each_network_call(self):
        self.own()
        calls = []

        def slow(*args, **kwargs):
            calls.append(kwargs["timeout"])
            clock.return_value += 0.09
            return self.client.data["repository"]

        self.adapter.client = slow
        with (
            patch("time.monotonic", return_value=time.monotonic()) as clock,
            self.assertRaisesRegex(APIError, "poll lease nearly expired"),
        ):
            poll.refresh(self.host.store, self.source.key, self.adapter, duration=0.35)
        self.assertEqual(len(calls), 1)
        self.assertLess(calls[0], 0.35)
        self.assertEqual(self.one("SELECT cursor FROM sources"), 0)

    def test_marker_budget_code_and_case_insensitive_author(self):
        from aos.adapters.github import MARKER_BUDGET

        with self.assertRaises(ValueError):
            self.adapter.validate(b"a" * (65537 - MARKER_BUDGET))
        code = "@ping and `@inline`\n```text\n@fenced\n```\n~~~\n@tilde\n~~~\n@last"
        rendered = self.adapter.render(
            code.encode(), {"escape_mentions": True}
        ).decode()
        self.assertEqual(
            rendered,
            code.replace("@ping", "@\u200bping").replace("@last", "@\u200blast"),
        )
        self.client.save([])
        msg = self.call("inbox", "send", "pr:12", "First").split()[0]
        row = self.client.rows()[0]
        row["user"]["login"] = "SAMPLE"
        self.client.save([row])
        self.assertIn("confirmed", self.call("inbox", "edit", msg, "updated"))

    def test_remote_keys_ignore_provider_name(self):
        from dataclasses import replace
        from aos.core.imports import object_key

        self.own()
        item = self.adapter.pull(self.source).items[-1]
        self.assertEqual(
            object_key(self.source, item),
            object_key(replace(self.source, provider="renamed"), item),
        )
        self.assertNotEqual(
            object_key(self.source, item),
            object_key(replace(self.source, host="other"), item),
        )
        self.assertFalse(
            self.one("SELECT count(*) FROM sqlite_schema WHERE name='follows'")
        )
        self.assertNotIn("RouteRule", vars(__import__("aos.sdk", fromlist=["*"])))

    def test_registry_policy_and_assignment_fixture_boundary(self):
        from aos.core import seats
        from aos.sdk import Request, Facts

        self.assertIs(self.host.registry.routing, self.host.store.routing)
        self.assertTrue(
            {"inspection", "protocol", "takeover"} <= set(Request.__annotations__)
        )
        self.assertTrue(
            {"bot", "collaborator", "remote_id", "author", "head", "merged", "state"}
            <= set(Facts.__annotations__)
        )
        self.host.registry.hints["pr"] = "custom"
        self.assertIn("report custom", self.call("pr", "--help"))
        with self.assertRaises(Failure):
            self.host.store.write(lambda tx: seats.claim(tx, "missing", "not-seeded"))
        self.assertFalse(self.one("SELECT count(*) FROM assignments"))

    def test_issue_view_bounded_discussion(self):
        self.client.data["issue"]["comments"] = 25
        self.client.save(
            [
                dict(self.client.rows()[0], body="Include B and C", id=i)
                for i in range(25)
            ]
        )
        result = self.call("issue", "view", "13")
        self.assertEqual(len(result["comments"]), 24)
        self.assertEqual(result["comments"][0]["body"], "Include B and C")
        self.assertIn("--comments", result["more"])
        self.assertFalse(self.one("SELECT count(*) FROM feeds"))

    def test_merge_retries_only_server_errors_on_reads(self):
        import subprocess
        from aos.adapters.github import Github, api
        from aos.core.actions import Action
        from aos.sdk import Attempt

        action = Action(
            "pr merge",
            "github",
            "main",
            self.source.topic,
            "sample/project",
            101,
            "sample",
            {},
            echo="state",
        )

        def reply(data):
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode(), b"")

        def error(status):
            return subprocess.CompletedProcess(
                [], 1, b"", f"gh: error (HTTP {status})".encode()
            )

        start = [reply(self.client.data["repository"]), reply({"login": "sample"})]
        with patch(
            "subprocess.run",
            side_effect=start + [error(502), reply(self.client.data["pr"])],
        ) as run:
            self.assertEqual(Github(None).candidate(action)["head"], "a" * 40)
            self.assertEqual(run.call_count, 4)
        for errors in ([error(502), error(502)], [error(403)]):
            with (
                patch("subprocess.run", side_effect=start + errors) as run,
                self.assertRaises(Failure),
            ):
                Github(None).candidate(action)
            self.assertEqual(run.call_count, 2 + len(errors))
        with patch("subprocess.run") as run, self.assertRaises(APIError):
            self.adapter.preflight(api, time.monotonic())("user")
        run.assert_not_called()
        payload = dict(
            repo=action.repo,
            topic=action.topic,
            kind=action.kind,
            head="a" * 40,
            params=dict(method="merge"),
        )
        attempt = Attempt(
            "op", 1, 1, "started", "sender", json.dumps(payload), 123, "boot"
        )
        with patch("subprocess.run", side_effect=[error(502)]) as run:
            self.assertEqual(Github(None).execute(attempt, 3).status, "uncertain")
            self.assertEqual(run.call_count, 1)

    def test_first_poll_sets_baseline_then_review_wakes_once(self):
        from aos.core import waits

        self.client.save([])
        self.call("pr", "claim", "12")
        self.call("pr", "ready", "12")
        self.call("inbox", "follow", "pr:12", "--until", "merged")
        seat = self.one("SELECT seat FROM subscriptions")
        counter = self.one("SELECT counter FROM seats")
        self.scan()
        self.assertFalse(waits.pending(self.db, seat))
        self.assertEqual(self.one("SELECT counter FROM seats"), counter)
        self.assertEqual(
            self.one("SELECT baseline FROM subscriptions"),
            self.one("SELECT version FROM topics WHERE id LIKE 'pr:%'"),
        )
        self.client.data["reviews"][0]["state"] = "APPROVED"
        self.scan()
        self.assertEqual(waits.pending(self.db, seat), 1)
        self.assertEqual(self.one("SELECT counter FROM seats"), counter + 1)
        self.assertEqual(self.call("inbox").count("· approved ·"), 1)
        self.scan()
        self.assertFalse(waits.pending(self.db, seat))

    def test_poll_completes_reviewer_once_on_merge_without_a_wake(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.client.save([])
        key = self.call("board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.call("seat", "start", "reviewer", "--assignment", key, actor=1)
        self.scan()
        self.assertEqual(self.one("SELECT status FROM assignments"), "claimed")
        counters = dict(self.db.execute("SELECT id,counter FROM seats"))
        self.client.data["pr"].update(merged=True, merged_at=self.endpoint_time(), state="closed")
        self.scan()
        self.scan()
        self.assertEqual(self.one("SELECT status FROM assignments"), "done")
        self.assertEqual(dict(self.db.execute("SELECT id,counter FROM seats")), counters)
        (done,) = [e for e in events if e["type"] == "assignment.done"]
        self.assertEqual(done["subject"], key)
        self.assertEqual(done["data"]["reason"], "endpoint")
        self.assertEqual(done["topic"], self.source.topic)
        self.assertEqual(
            done["cause"],
            self.one("SELECT event FROM observations WHERE object='state' ORDER BY rowid DESC"),
        )

    def test_closed_issue_and_unmerged_pr_finish_only_terminal_scopes(self):
        self.client.save([])
        self.call("issue", "claim", "13")
        self.call("pr", "link-issues", "12", "13")
        self.call("board", "assign", "pr:12", "--role", "reviewer")
        self.call("board", "assign", "issue:13", "pr:12", "--role", "owner")
        self.call("board", "assign", "issue:13", "issue:14", "--role", "owner")
        closed_at = self.endpoint_time()

        def statuses():
            return [r[0] for r in self.db.execute("SELECT status FROM assignments ORDER BY rowid")]

        self.scan()
        self.client.data["issue"].update(state="closed", closed_at=closed_at)
        self.scan_issue()
        self.assertEqual(statuses(), ["done", "pending", "pending", "pending"])
        self.client.data["pr"].update(state="closed", closed_at=closed_at)
        self.scan()
        self.assertEqual(statuses(), ["done", "done", "done", "pending"])
        self.client.data["issue"].update(state="open", closed_at=None)
        self.scan_issue()
        self.assertEqual(statuses(), ["claimed", "done", "pending", "pending"])

    def test_unmerged_pr_reopens_claim_and_routes_mail_only_to_active_work(self):
        self.client.save([])
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.own()
        owner = self.one("SELECT claimant FROM assignments")
        explicit = self.call("board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.call("seat", "start", "reviewer", "--assignment", explicit, actor=2)
        self.client.data["pr"].update(state="closed", closed_at=self.endpoint_time())
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM assignments WHERE status='done'"), 2)
        self.assertEqual(self.one("SELECT endpoint FROM assignments"), self.source.topic)
        self.call("board", "complete", explicit)
        self.client.data["pr"].update(state="open", closed_at=None)
        self.scan()
        self.scan()
        self.assertEqual(self.one("SELECT claimant FROM assignments WHERE status='claimed'"), owner)
        self.assertEqual(self.one("SELECT id FROM assignments WHERE status='done'"), explicit)
        self.assertFalse(self.one("SELECT count(*) FROM assignments WHERE endpoint IS NOT NULL"))
        (restored,) = [e for e in events if e["data"].get("reason") == "reopened"]
        self.assertEqual(restored["type"], "assignment.claimed")
        self.assertEqual(restored["cause"], self.one(
            "SELECT event FROM observations WHERE object='state' ORDER BY rowid DESC"
        ))
        self.call("inbox", "send", "pr:12", "PR resumed", "--local")
        self.assertIn("PR resumed", self.call("inbox", actor=1))
        self.assertNotIn("PR resumed", self.call("inbox", actor=2))

    def test_reopened_issue_restores_claim_unless_explicitly_retired(self):
        self.client.save([])
        self.call("issue", "claim", "13", actor=1)
        owner = self.one("SELECT claimant FROM assignments")
        self.client.data["issue"].update(state="closed", closed_at=self.endpoint_time())
        self.scan_issue()
        self.assertEqual(self.one("SELECT status FROM assignments"), "done")
        self.client.data["issue"].update(state="open", closed_at=None)
        self.scan_issue()
        self.assertEqual(self.one("SELECT claimant FROM assignments WHERE status='claimed'"), owner)
        self.call("inbox", "send", "issue:13", "Issue resumed", "--local")
        self.assertIn("Issue resumed", self.call("inbox", actor=1))
        self.client.data["issue"].update(state="closed", closed_at=iso(time.time() - 10))
        self.scan_issue()
        self.call("seat", "retire", actor=1)
        self.client.data["issue"].update(state="open", closed_at=None)
        self.scan_issue()
        self.assertEqual(self.one("SELECT status FROM assignments"), "pending")
        self.assertIsNone(self.one("SELECT claimant FROM assignments"))

    def test_late_first_poll_preserves_work_created_after_merge(self):
        self.client.save([])
        self.client.data["pr"].update(state="closed", merged=True, merged_at=iso(time.time() - 60))
        self.call("board", "assign", "pr:12", "--role", "reviewer")
        self.scan()
        self.assertEqual(self.one("SELECT verdict FROM topics"), "merged")
        self.assertEqual(self.one("SELECT status FROM assignments"), "pending")

    def issue_merge(self, *, closed=True, operator=False, linked=True, named_head=False):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.client.save([])
        if linked:
            self.call("pr", "link-issues", "12", "13")
        else:
            self.call("inbox", "follow", "pr:12", "--until", "merged")
            self.client.refs = [("sample/project", 13)]
            self.scan()
        self.call("inbox", "follow", "issue:13", "--until", "changed")
        self.call("inbox", "follow", "issue:13", "--until", "closed", actor=1)
        self.issue_followers = dict(self.db.execute(
            "SELECT condition,seat FROM subscriptions WHERE directive='' AND topic LIKE 'issue:%'"
        ))
        self.scan_issue()
        for actor in (0, 1):
            self.call("inbox", actor=actor)
        if closed:
            self.client.data["issue"].update(state="closed", closed_at=self.endpoint_time())
        with (
            patch.object(Sender, "push", return_value=Outcome("confirmed", "merged")),
            patch("aos.host.actions.time.sleep"),
        ):
            words = ["pr", "merge", "12"]
            if named_head:
                words.extend(["--head", "a" * 40])
            return self.host.dispatch(words, instance=self.people[0], operator=operator)

    def test_merge_records_linked_closure_before_next_poll(self):
        self.check_issue_closure()

    def test_merge_with_named_head_records_linked_closure(self):
        self.check_issue_closure(named_head=True)

    def test_merge_records_closing_reference_without_link(self):
        self.check_issue_closure(linked=False)

    def check_issue_closure(self, **options):
        self.call("board", "defer", "issue:13", "WAIT", "--until", "closed")
        _, notes = self.issue_merge(**options)
        self.assertIn("deferral lifted: WAIT", notes)
        self.assertIn("follow ended: closed", notes)
        self.assertIn("HOLDS nothing", notes)
        self.assertEqual(self.one("SELECT verdict FROM topics WHERE id LIKE 'issue:%'"), "closed")
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions WHERE topic LIKE 'issue:%'"), 0)
        for actor, condition in enumerate(("changed", "closed")):
            wake = self.db.execute(
                "SELECT wake FROM news WHERE topic LIKE 'issue:%' AND seat=?",
                (self.issue_followers[condition],),
            ).fetchone()[0]
            self.assertEqual(wake, condition == "closed")
            self.assertIn("NEWS issue:sample/project#13", self.call("inbox", actor=actor))
        self.scan_issue()
        for actor in (0, 1):
            self.assertNotIn("NEWS", self.call("inbox", actor=actor))

    def test_stale_merge_read_does_not_reopen_polled_closure(self):
        self.call("issue", "claim", "13")

        def stale_open(source, deadline, repositories):
            if self.client.data["issue"]["state"] == "open":
                self.client.data["issue"].update(state="closed", closed_at=self.endpoint_time())
                self.scan_issue()
            return "open", None

        with patch.object(self.host.providers["github-issues"], "issue_state", stale_open):
            self.issue_merge(closed=False)
        self.assertEqual(self.one("SELECT verdict FROM topics WHERE id LIKE 'issue:%'"), "closed")
        self.assertEqual(self.one("SELECT status FROM assignments"), "done")

    def test_operator_merge_wakes_both_issue_followers(self):
        _, notes = self.issue_merge(operator=True)
        self.assertNotIn("follow ended: closed", notes)
        self.assertEqual(self.one("SELECT count(*) FROM news WHERE topic LIKE 'issue:%' AND wake"), 2)

    def test_inspection_finds_delayed_closure_and_wakes_both_issue_followers(self):
        receipt, notes = self.issue_merge(closed=False)
        self.assertNotIn("HOLDS nothing", notes)
        self.assertEqual(self.one("SELECT verdict FROM topics WHERE id LIKE 'issue:%'"), "open")
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions WHERE topic LIKE 'issue:%'"), 2)
        self.client.data["issue"].update(state="closed", closed_at=self.endpoint_time())
        self.call("pr", "merge", "--inspect", receipt["attempt"])
        self.assertEqual(self.one("SELECT count(*) FROM news WHERE topic LIKE 'issue:%' AND wake"), 2)

    def test_receipt_preserves_work_assigned_after_issue_closed(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.client.save([])
        self.call("inbox", "follow", "issue:13", "--until", "closed")
        self.client.data["issue"].update(state="closed", closed_at=iso(time.time() - 60))
        self.scan_issue()
        self.call("board", "assign", "issue:13", "--role", "owner")
        self.call("pr", "link-issues", "12", "13")
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "merged")):
            self.call("pr", "merge", "12")
        self.assertEqual(self.one("SELECT status FROM assignments"), "pending")

    def test_receipt_closure_counts_when_another_issue_closes_by_poll(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.client.save([])
        self.call("board", "assign", "issue:13", "issue:14", "--role", "owner")
        closed_at = self.endpoint_time()
        self.call("pr", "link-issues", "12", "14")
        tracker = self.host.providers["github-issues"]
        with (
            patch.object(Sender, "push", return_value=Outcome("confirmed", "merged")),
            patch.object(tracker, "issue_state", return_value=("closed", time.time())),
        ):
            self.call("pr", "merge", "12")
        self.assertEqual(self.one("SELECT status FROM assignments"), "pending")
        self.client.data["issue"].update(state="closed", closed_at=closed_at)
        self.scan_issue()
        self.assertEqual(self.one("SELECT status FROM assignments"), "done")

    def test_reopen_after_receipt_and_late_open_poll_after_confirmed_merge(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.client.save([])
        self.call("issue", "claim", "13")
        self.call("pr", "claim", "12")
        self.call("pr", "link-issues", "12", "13")
        self.scan_issue()
        self.client.data["issue"].update(state="closed", closed_at=self.endpoint_time())
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "merged")):
            receipt, warnings = self.host.dispatch(["pr", "merge", "12"], instance=self.people[0])
        self.assertIn("HOLDS nothing", warnings)
        self.assertCountEqual(receipt["completed"], [r[0] for r in self.db.execute("SELECT id FROM assignments")])
        self.assertEqual(self.one("SELECT count(*) FROM assignments WHERE status='done'"), 2)
        self.assertEqual(receipt["issues"], {"issue:sample/project#13": "closed"})
        self.client.data["issue"].update(state="open", closed_at=None)
        self.scan_issue()
        self.scan()
        self.assertEqual(self.one("SELECT endpoint FROM assignments WHERE status='done'"), self.source.topic)
        self.assertEqual(self.one("SELECT count(*) FROM assignments WHERE status='claimed'"), 1)

    def test_polled_check_transitions_wake_once_and_keep_routine_news(self):
        from aos.core import waits

        self.client.save([])
        self.call("inbox", "follow", "pr:12", "--until", "merged")
        seat = self.one("SELECT seat FROM subscriptions")
        check = dict(id=1, name="unit", head_sha="a" * 40, status="in_progress")
        other = dict(id=2, name="obsolete", head_sha="b" * 40, conclusion="failure")
        self.client.data["checks"]["check_runs"] = [check, other]
        self.scan()
        self.assertFalse(waits.pending(self.db, seat))
        check["conclusion"] = "success"
        self.scan()
        self.assertFalse(waits.pending(self.db, seat))
        check["conclusion"] = "failure"
        self.scan()
        self.assertEqual(waits.pending(self.db, seat), 1)
        page = self.call("inbox")
        for state in ("pending", "green", "failure"):
            self.assertIn(f"NEWS {self.source.topic} · {state}", page)
        self.scan()
        self.assertFalse(waits.pending(self.db, seat))
        self.client.data["pr"]["mergeable"] = False
        self.scan()
        self.assertEqual(waits.pending(self.db, seat), 1)
        self.assertIn("merge conflict", self.call("inbox"))
        self.scan()
        self.assertFalse(waits.pending(self.db, seat))
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "merged")

    def test_terminal_first_poll_wakes_follow_once(self):
        self.client.save([])
        self.call("inbox", "follow", "pr:12", "--until", "merged")
        self.client.data["pr"].update(merged=True, state="closed")
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM news"), 1)
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))
        self.scan()
        self.assertEqual(self.one("SELECT count(*) FROM news"), 1)
        self.assertEqual(
            self.one("SELECT verdict FROM topics WHERE id LIKE 'pr:%'"), "merged"
        )

    def test_initial_open_does_not_consume_changed_follow(self):
        self.client.save([])
        self.call("inbox", "follow", "pr:12", "--until", "changed")
        self.scan()
        self.assertFalse(self.one("SELECT count(*) FROM news"))
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "changed")
        self.client.data["pr"]["head"]["sha"] = "c" * 40
        self.scan()
        self.assertIn("NEWS", self.call("inbox"))
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))

    def test_imported_verdict_to_issue_owner_and_conflict_transition(self):
        self.client.save([])
        self.call("issue", "claim", "13")
        self.call("pr", "link-issues", "12", "13")
        self.call("inbox", "follow", "pr:12", "--until", "merged", actor=1)
        self.client.data["reviews"][0]["state"] = "CHANGES_REQUESTED"
        self.scan()
        for i in (0, 1):
            self.assertIn("changes_requested", self.call("inbox", actor=i))
        self.assertIn("Changes requested by sample", self.call("report", "pr:12"))
        for mergeable, expected in ((None, 0), (False, 2), (False, 0)):
            self.client.data["pr"]["mergeable"] = mergeable
            self.scan()
            self.assertEqual(
                self.one(
                    "SELECT count(*) FROM news WHERE presented=0 AND summary LIKE '%conflict%'"
                ),
                expected,
            )
            for i in (0, 1):
                self.call("inbox", actor=i)
        self.client.data["pr"]["merged"] = True
        self.scan()
        self.assertIn("merged", self.call("inbox", actor=1))
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))

    def test_merge_receipt_rechecks_open_and_flags_unknown(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.call("pr", "link-issues", "12", "13", "14", "15")
        for issue in ("13", "14", "15"):
            self.call("issue", "claim", issue)
        self.call("board", "assign", "pr:12", "issue:13", "--role", "owner")
        self.call("board", "assign", "issue:13", "issue:14", "--role", "owner")
        closed_at = self.endpoint_time()
        reads = {13: ["open", "closed"], 14: ["open"] * 3, 15: ["unknown"]}
        tracker = self.host.providers["github-issues"]

        def get(url, **kwargs):
            if url.endswith("project"):
                return self.client.data["repository"]
            state = reads[int(url.split("/")[-1])].pop(0)
            if state == "unknown":
                raise APIError()
            return dict(state=state, closed_at=closed_at if state == "closed" else None)

        with (
            patch.object(tracker, "client", side_effect=get) as reads_client,
            patch("aos.host.actions.time.sleep") as sleep,
            patch.object(
                Sender, "push", return_value=Outcome("confirmed", "merged")
            ) as push,
        ):
            receipt, warnings = self.host.dispatch(
                ["pr", "merge", "12"], instance=self.people[0]
            )
        self.assertEqual(push.call_count, 1)
        self.assertEqual(
            receipt["issues"],
            {
                f"issue:sample/project#{n}": s
                for n, s in enumerate(("closed", "open", "unknown"), 13)
            },
        )
        self.assertIsNone(receipt["closing"])
        self.assertFalse(any(reads.values()))
        self.assertEqual(
            [r[0] for r in self.db.execute("SELECT status FROM assignments ORDER BY rowid")],
            ["done", "claimed", "claimed", "done", "pending"],
        )
        self.assertEqual(
            sum(c.args[0].endswith("project") for c in reads_client.call_args_list), 1
        )
        self.assertEqual(
            [c.args[0] for c in sleep.call_args_list if c.args[0] >= 1], [1, 2]
        )
        self.assertIn("still open", str(warnings))
        self.assertIn("closure unknown", str(warnings))

    def test_linked_assignment_write_failure_preserves_merge_receipt(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.call("pr", "link-issues", "12", "13")
        self.call("issue", "claim", "13")
        self.client.data["issue"].update(state="closed", closed_at=self.endpoint_time())
        tracker = self.host.providers["github-issues"]
        with patch.object(Sender, "push", return_value=Outcome("confirmed", "merged")) as push:
            with (
                patch.object(self.host.store, "write", wraps=self.host.store.write) as write,
                patch.object(tracker, "issue_state") as read,
            ):
                def block_writer(*args):
                    write.side_effect = Failure("STATE_BUSY")
                    return "closed", time.time()

                read.side_effect = block_writer
                receipt, warnings = self.host.dispatch(["pr", "merge", "12"], instance=self.people[0])
            self.assertEqual(receipt["status"], "confirmed")
            self.assertIn(f"aos pr merge --inspect {receipt['attempt']}", str(warnings))
            self.assertEqual(self.one("SELECT status FROM assignments"), "claimed")
            self.call("pr", "merge", "--inspect", receipt["attempt"])
            self.assertEqual(self.one("SELECT status FROM assignments"), "done")
            self.assertEqual(push.call_count, 1)

    def test_base_only_change_and_stack_ancestry(self):
        self.client.save([])
        self.call("pr", "claim", "12")
        row = self.client.data["pr"]
        row["head"].update(ref="middle", repo={"id": 101})
        row["base"].update(ref="bottom", repo={"id": 101}, sha="b" * 40)
        behind = 0
        strict = False
        calls = []

        def get(url, *args, **kwargs):
            if url == "graphql":
                return self.client(url, *args, **kwargs)
            if "/compare/" in url:
                calls.append("compare")
                self.assertIn(
                    row["base"]["ref"].replace("/", "%2F") + "..." + row["head"]["sha"],
                    url,
                )
                return {"behind_by": behind, "base_commit": {"sha": "c" * 40}}
            if "/protection/" in url:
                calls.append("protection")
                return {"strict": strict}
            return self.client(url, **kwargs)

        self.adapter.client = get

        def preview():
            return str(
                self.host.dispatch(
                    ["pr", "merge", "12"], instance=self.people[0], dry_run=True
                )[1]
            )

        self.scan()
        self.assertNotIn("behind base", preview())
        self.scan()
        self.assertEqual(calls, ["compare"])
        # The pull response can lag the live tip returned by compare.
        row["base"]["sha"] = "d" * 40
        behind = 1
        self.scan()
        self.assertIn("up-to-date branches not required", preview())
        from aos.adapters.github import normalize
        from aos.core import imports

        lower = topics.source(self.host.layers, "pr:sample/project#11")
        lower_row = dict(
            row,
            id=100,
            head=dict(ref="bottom", sha="c" * 40, repo=dict(id=101)),
            base=dict(ref="main"),
        )
        self.call("pr", "claim", "11")
        item = normalize(lower, "101/pr/100", "state", lower_row)
        self.host.store.write(
            lambda tx: imports.accept(tx, lower, item, None, time.time())
        )
        self.assertIn(
            "does not contain pr:sample/project#11", self.call("report", "pr:12")
        )
        self.scan()
        self.assertEqual(calls, ["compare", "compare", "protection"])
        row["head"]["sha"] = "e" * 40
        self.scan()
        self.assertEqual(calls.count("compare"), 3)
        self.assertEqual(calls.count("protection"), 1)
        strict = True
        with patch("time.time", return_value=time.time() + 3601):
            self.scan()
            self.assertNotIn("up-to-date branches not required", preview())
            self.assertEqual(calls.count("compare"), 4)
            self.assertEqual(calls.count("protection"), 2)
            behind = 0
            row["base"]["ref"] = "stack/new"
            self.scan()
            self.assertEqual(calls.count("compare"), 5)
            self.assertNotIn("Stack ancestry break", self.call("report", "pr:12"))

    def test_pr_creation_subscribes_creator_without_follow(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.client.save([])
        self.client.data["reviews"][0]["state"] = "APPROVED"
        with (
            patch.object(
                type(self.adapter),
                "candidate",
                return_value=dict(
                    resource="101/create/topic", head="a" * 40, target="main"
                ),
            ),
            patch.object(
                Sender, "push", return_value=Outcome("confirmed", self.source.topic)
            ),
        ):
            self.call(
                "pr", "create", "--branch", "topic", "--title", "Work", "--lane", "x"
            )
        with self.assertRaisesRegex(Failure, "REJECTED") as error:
            self.call("pr", "approve", "12", actor=1)
        self.assertIn("--approve-comment", error.exception.details["next"])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.one("SELECT id FROM feeds"), self.source.key)
        self.assertEqual(
            self.one("SELECT lane FROM linked_topics WHERE topic LIKE 'pr:%'"), "x"
        )
        self.scan()
        self.assertIn("approved", self.call("inbox"))

    def test_green_accepts_skipped_and_neutral_but_warns_cancelled_and_stale(self):
        self.client.save([])
        self.call("inbox", "follow", "pr:12", "--until", "green")
        checks = [
            dict(id=i, name=state, head_sha="a" * 40, conclusion=state)
            for i, state in enumerate(("success", "neutral", "cancelled", "stale"))
        ]
        self.client.data["checks"]["check_runs"] = checks
        self.scan()
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "green")
        report = self.call("report", "pr:12")
        self.assertIn("Checks · 2/4 passing", report)
        for state in ("cancelled", "stale"):
            self.assertIn(f"Failed check {state} at head", report)
        for run in checks[2:]:
            run["conclusion"] = "skipped"
        self.scan()
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))
        self.assertIn("green", self.call("inbox"))
        self.assertIn("Checks · 4/4 passing", self.call("report", "pr:12"))

    def test_author_cannot_submit_native_approval(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        self.client.data["pr"]["user"] = {"login": "SAMPLE"}
        self.call("seat", "start", "reviewer")
        with patch.object(
            Sender, "push", return_value=Outcome("confirmed", "COMMENTED")
        ) as push:
            # A cold preflight can learn the author, but must never dispatch.
            with self.assertRaisesRegex(Failure, "REJECTED"):
                self.call("pr", "approve", "12")
            self.call("inbox", "follow", "pr:12", "--until", "merged")
            self.scan()
            self.client.calls.clear()
            with self.assertRaisesRegex(Failure, "REJECTED") as error:
                self.call("pr", "approve", "12", "--head", "a" * 40)
            self.assertIn("aos pr review", error.exception.details["message"])
            self.assertIn("--approve-comment", error.exception.details["next"])
            self.assertEqual(self.client.calls, [])
            push.assert_not_called()
            self.assertFalse(self.one("SELECT count(*) FROM attempts"))
            self.call("pr", "review", "12", "--approve-comment", "--body", "Checked")
            push.assert_called_once()

    def test_unpolled_dismissal_allows_fresh_approval(self):
        from aos.host.sync import Sender
        from aos.sdk import Outcome

        review = self.client.data["reviews"][0]
        review.update(
            state="APPROVED",
            html_url="https://example.invalid/pull/12#pullrequestreview-300",
        )
        self.call("pr", "ready", "12")
        with patch.object(
            Sender,
            "push",
            return_value=Outcome(
                "confirmed", "APPROVED · 300", url=review["html_url"], review_id=300
            ),
        ) as push:
            first = self.call("pr", "approve", "12")
            self.assertEqual(self.call("pr", "approve", "12"), first)
            self.assertEqual(push.call_count, 1)
            review["state"] = "DISMISSED"
            second = self.call("pr", "approve", "12")
            self.assertNotEqual(first["attempt"], second["attempt"])
            self.assertEqual(push.call_count, 2)
        self.assertEqual(
            sum(path.endswith("/reviews/300") for path in self.client.calls), 2
        )

    def test_merge_refresh_uses_reservation_deadline(self):
        from aos.host.sync import Sender
        from aos.adapters.github import ServerError

        original = type(self.adapter).candidate

        def candidate(adapter, action, *, deadline=None):
            if deadline is not None:
                self.assertEqual(deadline, self.one("SELECT deadline FROM merge_locks"))
                with (
                    patch(
                        "aos.adapters.github.time.monotonic",
                        side_effect=[deadline - 1, deadline],
                    ),
                    patch.object(
                        adapter, "client", side_effect=ServerError()
                    ) as client,
                ):
                    try:
                        return original(adapter, action, deadline=deadline)
                    finally:
                        self.assertEqual(client.call_count, 1)
            return original(adapter, action)

        with (
            patch.object(type(self.adapter), "candidate", candidate),
            patch.object(Sender, "push") as push,
            self.assertRaises(Failure) as err,
        ):
            self.call("pr", "merge", "12")
        self.assertEqual(err.exception.code, "UNAVAILABLE")
        push.assert_not_called()
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))

    def self_authored(self):
        """One account opened the PR and holds every role."""
        self.client.data["pr"]["user"] = {"login": "Sample"}
        self.call("pr", "claim", "12")
        for actor in (1, 2):
            self.call("seat", "start", "reviewer", actor=actor)
        self.direct_sender()
        self.enterContext(patch.object(self.adapter, "close", Mock(), create=True))
        self.enterContext(patch.object(
            self.adapter, "push", lambda attempt, payload: self.adapter.execute(attempt, 2)))

    def request(self, body="1. Add a test", actor=1, **flags):
        return self.host.dispatch(
            ["pr", "request-changes", "12", "--head", "a" * 40, "--body", body],
            instance=self.people[actor], **flags)

    def merge_preview(self):
        return self.host.dispatch(["pr", "merge", "12"], instance=self.people[0], dry_run=True)[1]

    def forget_local_reviews(self):
        """Leave only what another machine or a rebuilt project imports."""
        self.db.execute("DELETE FROM workflow WHERE category='review'")
        self.db.execute("DELETE FROM facts")
        self.db.execute("DELETE FROM observations")

    def seat_id(self, actor):
        return self.one("SELECT id FROM seats WHERE role='reviewer' ORDER BY number LIMIT 1 OFFSET "
                        + str(actor - 1))

    def test_own_pr_change_request_is_a_marked_comment(self):
        self.self_authored()
        receipt, warnings = self.request()
        self.assertEqual((receipt["status"], receipt["verdict"], receipt["form"]),
                         ("confirmed", "changes_requested", "comment"))
        self.assertIn("GitHub does not enforce it", str(warnings))
        row = self.client.data["reviews"][-1]
        self.assertEqual(row["state"], "COMMENTED")
        self.assertEqual(row["body"].splitlines(), [
            "Changes requested (review comment)",
            f"<!-- aos:review verdict=changes_requested seat={self.seat_id(1)} "
            f"operation={receipt['attempt']} -->",
            "", "1. Add a test"])
        self.assertIn(f"changes_requested · {'a' * 40}", self.call("inbox"))
        self.assertTrue(self.merge_preview()[0].startswith("Changes requested by @reviewer-"))
        self.scan()
        # The import of our own review adds no second verdict and no second notice.
        self.assertEqual(self.call("report", "pr:12").count("Changes requested by"), 1)
        self.assertEqual(self.one("SELECT count(*) FROM mail WHERE title LIKE '%changes_requested%'"), 1)
        # Inspection of the confirmed attempt repeats the form.
        self.assertEqual(self.call("pr", "request-changes", "--inspect", receipt["attempt"])["form"], "comment")

    def test_other_author_gets_native_change_request(self):
        self.self_authored()
        self.client.data["pr"]["user"] = {"login": "someone"}
        receipt, warnings = self.request()
        self.assertNotIn("form", receipt)
        self.assertNotIn("does not enforce", str(warnings))
        row = self.client.data["reviews"][-1]
        self.assertEqual((row["state"], row["body"]), (
            "CHANGES_REQUESTED",
            f"<!-- aos:review-id {receipt['attempt']} -->\n\n1. Add a test"))

    def test_own_pr_approval_is_still_refused_without_a_comment(self):
        self.self_authored()
        with self.assertRaisesRegex(Failure, "REJECTED"):
            self.call("pr", "approve", "12", actor=1)
        self.assertEqual(len(self.client.data["reviews"]), 1)

    def test_change_request_dry_run_names_its_form(self):
        self.self_authored()
        self.client.calls.clear()
        self.assertIn("PR author unknown", str(self.request(dry_run=True)[1]))
        self.assertEqual(self.client.calls, [])
        self.scan()
        self.client.calls.clear()
        text = str(self.request(dry_run=True)[1])
        self.assertIn("Will publish a review comment, because sample opened the PR", text)
        self.assertEqual(self.client.calls, [])
        self.client.data["pr"].update(user={"login": "someone"}, updated_at=iso(time.time()))
        self.scan()
        self.assertIn("Will publish a native change request", self.request(dry_run=True)[1])
        self.assertEqual(len(self.client.data["reviews"]), 1)
        self.assertFalse(self.one("SELECT count(*) FROM attempts"))

    def requests(self):
        return [line for line in self.merge_preview() if line.startswith("Changes requested")]

    def edit(self, row, **fields):
        """Change a review that a poll already imported."""
        row.update(fields)
        self.client.data["pr"]["updated_at"] = iso(time.time())
        self.scan()

    def test_imported_text_opens_a_request_and_never_closes_one(self):
        self.self_authored()
        self.request()
        self.request("2. Fix the name", actor=2)
        self.forget_local_reviews()
        self.scan()
        self.assertEqual(self.requests(), [f"Changes requested by {self.alias_of(i)} at head" for i in (1, 2)])
        self.assertIn("changes_requested", self.call("inbox"))
        for actor in (1, 2):
            self.call("pr", "review", "12", "--approve-comment", "--body", "Fixed", actor=actor)
        self.forget_local_reviews()
        self.scan()
        self.assertEqual(len(self.requests()), 2)
        first = next(r for r in self.client.data["reviews"] if "1. Add a test" in r["body"])
        self.edit(first, body="Never mind")
        self.assertEqual(len(self.requests()), 2)
        self.edit(first, state="DISMISSED")
        self.assertEqual(len(self.requests()), 1)

    def push(self, letter):
        self.client.data["pr"].update(head={"sha": letter * 40}, updated_at=iso(time.time()))
        self.scan()

    def review(self, *words, actor, letter):
        return self.call("pr", *words, "--head", letter * 40, "--body", "Text", actor=actor)

    def alias_of(self, actor):
        return self.db.execute("SELECT alias FROM seats WHERE id=?", (self.seat_id(actor),)).fetchone()[0]

    def carried(self, actor=1, letter="a"):
        return f"Changes requested by {self.alias_of(actor)} at {letter * 7} · not reviewed again since"

    def history(self):
        """The report's lines about a change request at an older head."""
        return [line for line in self.call("report", "pr:12").splitlines()
                if "changes_requested" in line and "a" * 40 in line and "=" not in line]

    def check_history(self, outcome):
        lines = self.history()
        self.assertEqual(len(lines), 2, lines)
        for line in lines:
            self.assertNotIn("historical", line)
            self.assertIn(outcome, line)
        self.assertEqual(outcome.startswith("not reviewed"), bool(self.requests()))

    def test_report_history_gives_the_outcome_of_a_change_request(self):
        self.self_authored()
        self.client.data["pr"]["user"] = {"login": "someone"}
        self.request()
        self.push("b")
        self.check_history("not reviewed again since")
        request = self.client.data["reviews"][-1]
        self.edit(request, state="DISMISSED")
        self.check_history("dismissed on GitHub")
        self.edit(request, state="CHANGES_REQUESTED")
        self.check_history("not reviewed again since")
        self.push("c")
        self.review("review", "12", "--approve-comment", actor=1, letter="c")
        # The current sign-off takes the reviewer's line. The next push shows both rows again.
        self.push("d")
        self.assertIn("closed by approved-comment at ccccccc", str(self.history()))
        self.assertEqual(self.requests(), [])
        self.assertIn("approved-comment at " + "c" * 40 + " · historical", self.call("report", "pr:12"))

    def test_change_request_stays_open_after_a_push(self):
        self.self_authored()
        self.request()
        self.push("b")
        line = self.carried()
        self.assertEqual(self.merge_preview()[0], line)
        self.assertEqual(self.requests(), [line])
        self.assertEqual(self.call("report", "pr:12").splitlines()[1], line)
        for dry_run in (True, False):
            _, warnings = self.host.dispatch(
                ["pr", "ready", "12", "--head", "b" * 40], instance=self.people[0], dry_run=dry_run)
            self.assertEqual(warnings[0], line)
        # Neither a comment of this reviewer nor the approval of another one ends it.
        self.review("review", "12", actor=1, letter="b")
        self.review("review", "12", "--approve-comment", actor=2, letter="b")
        self.assertEqual(self.requests(), [line])
        self.push("c")
        self.assertEqual(self.requests(), [line])
        self.review("review", "12", "--approve-comment", actor=1, letter="c")
        self.assertEqual(self.requests(), [])
        self.push("d")
        self.assertEqual(self.requests(), [])

    def test_sign_off_on_the_same_head_keeps_the_request_closed_after_a_push(self):
        self.self_authored()
        self.request()
        self.review("review", "12", "--approve-comment", actor=1, letter="a")
        self.assertEqual(self.requests(), [])
        self.push("b")
        self.assertEqual(self.requests(), [])
        self.assertIn("closed by approved-comment at aaaaaaa", str(self.history()))

    def test_force_push_back_shows_only_the_latest_request_of_a_seat(self):
        self.self_authored()
        self.request()
        self.push("b")
        self.review("request-changes", "12", actor=1, letter="b")
        self.push("a")
        self.assertEqual(self.requests(), [self.carried(letter="b")])
        self.assertEqual(self.call("report", "pr:12").count("Changes requested by"), 1)
        self.assertIn("closed by changes_requested at bbbbbbb", str(self.history()))

    def test_closed_pr_has_no_open_request_until_it_is_reopened(self):
        self.self_authored()
        self.request()
        at_head = [f"Changes requested by {self.alias_of(1)} at head"]
        for letter, expected in (("a", at_head), ("b", [self.carried()])):
            with self.subTest(head=letter):
                self.push(letter)
                self.assertEqual(self.requests(), expected)
                self.client.data["pr"].update(state="closed", closed_at=iso(time.time()))
                self.push(letter)
                self.assertEqual(self.requests(), [])
                report = self.call("report", "pr:12")
                self.assertNotIn("Changes requested by", report)
                self.assertIn("closed with the PR", report)
                self.client.data["pr"].update(state="open", closed_at=None)
                self.push(letter)
                self.assertEqual(self.requests(), expected)

    def test_imported_request_closes_on_the_same_head_too(self):
        self.self_authored()
        self.request()
        self.forget_local_reviews()
        self.scan()
        self.assertEqual(self.requests(), [f"Changes requested by {self.alias_of(1)} at head"])
        self.review("review", "12", "--approve-comment", actor=1, letter="a")
        self.assertEqual(self.requests(), [])
        self.assertIn("changes_requested · closed by approved-comment at aaaaaaa", self.call("report", "pr:12"))

    def test_newer_change_request_replaces_the_older_one(self):
        self.self_authored()
        self.request()
        self.push("b")
        self.review("request-changes", "12", actor=1, letter="b")
        self.assertEqual(self.requests(), [f"Changes requested by {self.alias_of(1)} at head"])
        self.push("c")
        self.assertEqual(self.requests(), [self.carried(letter="b")])

    def test_dismissal_and_closure_end_an_older_change_request(self):
        self.self_authored()
        self.client.data["pr"]["user"] = {"login": "someone"}
        self.request()
        self.request(actor=2)
        self.push("b")
        self.assertCountEqual(self.requests(), [self.carried(1), self.carried(2)])
        self.edit(self.client.data["reviews"][-1], state="DISMISSED")
        self.assertEqual(self.requests(), [self.carried(1)])
        self.client.data["pr"].update(state="closed", closed_at=iso(time.time()), updated_at=iso(time.time()))
        self.scan()
        self.assertNotIn("not reviewed again since", self.call("report", "pr:12"))

    def test_change_request_of_a_retired_reviewer_stays_and_says_so(self):
        self.self_authored()
        self.request()
        self.push("b")
        self.call("seat", "retire", actor=1)
        self.assertEqual(self.requests(), [self.carried() + " · reviewer retired for good"])
        # An automatic retirement ends when the reviewer comes back.
        self.db.execute("UPDATE seats SET auto_memberships='[]' WHERE id=?", (self.seat_id(1),))
        self.assertEqual(self.requests(), [self.carried()])

    def test_merge_after_a_push_shows_the_older_request_and_proceeds(self):
        self.self_authored()
        self.request()
        self.push("b")
        original = self.adapter.client

        def send(path, method="GET", *args, **kwargs):
            if path.endswith("/merge"):
                return dict(merged=True, sha="c" * 40)
            return original(path, method, *args, **kwargs)

        with patch.object(self.adapter, "client", send):
            receipt, warnings = self.host.dispatch(
                ["pr", "merge", "12", "--head", "b" * 40], instance=self.people[0])
        self.assertEqual((receipt["status"], warnings[0]), ("confirmed", self.carried()))

    def test_imported_change_request_of_a_login_follows_the_same_rule(self):
        self.call("pr", "claim", "12")
        row = self.client.data["reviews"][0]
        row["state"] = "CHANGES_REQUESTED"
        self.scan()
        self.push("b")
        line = "Changes requested by sample at aaaaaaa · not reviewed again since"
        self.assertEqual(self.requests(), [line])
        later = dict(row, id=row["id"] + 1, commit_id="b" * 40, html_url="https://example.test/1",
                     submitted_at=iso(time.time()))
        self.client.data["reviews"].append(dict(later, state="COMMENTED"))
        self.scan()
        self.assertEqual(self.requests(), [line])
        self.client.data["reviews"].append(dict(later, id=later["id"] + 1, html_url="https://example.test/2",
                                                state="APPROVED"))
        self.push("b")
        self.assertEqual(self.requests(), [])

    def test_imported_change_request_stays_until_its_seat_decides(self):
        self.self_authored()
        self.request()
        self.forget_local_reviews()
        self.client.data["pr"].update(head={"sha": "b" * 40}, updated_at=iso(time.time()))
        self.scan()
        self.assertEqual(self.requests(), [self.carried()])
        self.assertRegex(self.call("report", "pr:12"),
                         "changes_requested at " + "a" * 40 + " · not reviewed again since")
        self.review("review", "12", "--approve-comment", actor=2, letter="b")
        self.assertEqual(self.requests(), [self.carried()])
        self.review("review", "12", "--approve-comment", actor=1, letter="b")
        self.assertEqual(self.requests(), [])

    def test_merge_shows_change_request_first_and_proceeds(self):
        self.self_authored()
        self.request()
        original = self.adapter.client

        def send(path, method="GET", *args, **kwargs):
            if path.endswith("/merge"):
                return dict(merged=True, sha="c" * 40)
            return original(path, method, *args, **kwargs)

        self.call("board", "hold", "pr:12", "WAIT")
        with patch.object(self.adapter, "client", send):
            receipt, warnings = self.host.dispatch(["pr", "merge", "12"], instance=self.people[0])
        self.assertEqual(receipt["status"], "confirmed")
        self.assertTrue(warnings[0].startswith("Changes requested by @reviewer-"), warnings)
        self.assertIn("WAIT", str(warnings))

    def test_lost_change_request_is_found_by_its_own_operation(self):
        from aos.core import verdicts
        from aos.sdk import Outcome

        self.self_authored()
        self.request()
        self.call("pr", "review", "12", "--approve-comment", "--body", "Fixed", actor=1)

        def lost(attempt, payload):
            self.adapter.execute(attempt, 2)
            return Outcome("uncertain", "GitHub response lost")

        with patch.object(self.adapter, "push", lost), self.assertRaises(Failure) as error:
            self.request()
        self.assertEqual(error.exception.code, "UNCERTAIN")
        attempt = error.exception.details["attempt"]
        url = self.client.data["reviews"][-1]["html_url"]
        # A poll can import the review before the inspection confirms it.
        self.scan()
        self.assertEqual(len(self.requests()), 1)
        with self.assertRaisesRegex(Failure, "UNCERTAIN"):
            self.request()
        confirming = time.time()
        receipt, warnings = self.host.dispatch(
            ["pr", "request-changes", "--inspect", attempt], instance=self.people[1])
        self.assertEqual((receipt["status"], receipt["form"], receipt["url"]), ("confirmed", "comment", url))
        self.assertIn("GitHub does not enforce it", str(warnings))
        self.assertEqual(len(self.client.data["reviews"]), 4)
        self.assertEqual(len(self.requests()), 1)

        request, = (r for r in verdicts.requests(self.db, self.source.topic, reviewer=self.seat_id(1)) if r.open)
        self.assertGreaterEqual(request.recorded, confirming)

    def marked(self, body="Fix"):
        from aos.core import verdicts

        return verdicts.stamp("changes_requested", "s" + "1" * 32, "2" * 32, body)

    def test_local_record_decides_over_published_text(self):
        self.self_authored()
        self.request()
        request = self.client.data["reviews"][-1]
        self.scan()
        self.edit(request, body="Never mind")
        self.assertEqual(len(self.requests()), 1)
        # A v0.10.0 poll stores the same review as a plain comment.
        self.db.execute("""UPDATE facts SET version='old',details=json_remove(json_set(details,
            '$.state','COMMENTED'),'$.seat') WHERE kind='review'""")
        self.assertEqual(len(self.requests()), 1)
        # GitHub's clock can be ahead. The later local verdict still closes the request.
        request["submitted_at"] = iso(time.time() + 3600)
        self.call("pr", "review", "12", "--approve-comment", "--body", "Fixed", actor=1)
        signoff = self.client.data["reviews"][-1]
        self.scan()
        self.assertEqual(self.requests(), [])
        # An edit cannot turn a review that this store published into a request.
        self.edit(signoff, body=self.marked())
        self.assertEqual(self.requests(), [])
        self.call("pr", "review", "12", "--body", "Question?", actor=2)
        self.edit(self.client.data["reviews"][-1], body=self.marked())
        self.assertEqual(self.requests(), [])

    def test_review_marker_needs_a_trusted_account_and_its_place(self):
        from aos.adapters.github import normalize

        body = self.marked()
        line = body.splitlines()[1]
        good = "CHANGES_REQUESTED"
        for association, login, text, state, expected in (
            ("COLLABORATOR", "other", body, "COMMENTED", good),
            ("MEMBER", "other", body.replace("\n", "\r\n"), "COMMENTED", good),
            ("NONE", "Sample", body, "COMMENTED", good),
            ("OWNER", "other", self.marked("Quote " + line), "COMMENTED", good),
            ("OWNER", "other", body + "\n<!-- aos:review-id " + "3" * 32 + " -->", "COMMENTED", good),
            ("NONE", "other", body, "COMMENTED", "COMMENTED"),
            ("CONTRIBUTOR", "other", body, "COMMENTED", "COMMENTED"),
            ("OWNER", "other", "> " + body, "COMMENTED", "COMMENTED"),
            ("OWNER", "other", "Quote\n\n" + body, "COMMENTED", "COMMENTED"),
            ("OWNER", "other", body + "\n" + line, "COMMENTED", "COMMENTED"),
            ("OWNER", "other", body.replace(line, line + "\n" + line), "COMMENTED", "COMMENTED"),
            ("OWNER", "other", body.replace("s" + "1" * 32, "sample"), "COMMENTED", "COMMENTED"),
            ("OWNER", "other", body.replace("seat=s" + "1" * 32 + " ", ""), "COMMENTED", "COMMENTED"),
            ("OWNER", "other", None, "COMMENTED", "COMMENTED"),
            ("OWNER", "other", body, "DISMISSED", "DISMISSED"),
        ):
            with self.subTest(association=association, login=login, text=text):
                facts = normalize(self.source, "101/pr/102", "reviews", dict(
                    self.client.data["reviews"][0], author_association=association,
                    user=dict(login=login), body=text, state=state)).facts
                self.assertEqual(facts["state"], expected)
                self.assertEqual("seat" in facts, expected == good)

    def lose(self, *words, actor, posted=True):
        """Run a review whose response is lost. Return its attempt."""
        from aos.sdk import Outcome

        def push(attempt, payload):
            if posted:
                self.adapter.execute(attempt, 2)
            return Outcome("uncertain", "GitHub response lost")

        with patch.object(self.adapter, "push", push), self.assertRaises(Failure) as error:
            self.call("pr", *words, actor=actor)
        self.assertEqual(error.exception.code, "UNCERTAIN")
        return error.exception.details["attempt"]

    def test_signoff_of_another_seat_never_confirms_a_lost_one(self):
        self.self_authored()
        signoff = ("review", "12", "--approve-comment", "--body", "Checked")
        self.call("pr", *signoff, actor=1)
        self.request(actor=2)
        attempt = self.lose(*signoff, actor=2, posted=False)
        # A v0.10.0 sign-off has no operation, so it proves nothing either.
        self.client.data["reviews"].append(dict(
            self.client.data["reviews"][-1], id=390,
            body="Approved (comment sign-off)\n<!-- aos:review verdict=approved-comment -->\n\nChecked"))
        with self.assertRaisesRegex(Failure, "UNCERTAIN"):
            self.call("pr", "review", "--inspect", attempt, actor=2)
        self.assertEqual(len(self.requests()), 1)

    REVIEWS = (
        ("approve", "12", "--body", "Checked"),
        ("approve", "12"),
        ("request-changes", "12", "--body", "Fix"),
        ("review", "12", "--body", "Question?"),
    )

    def test_equal_review_of_another_seat_never_confirms_a_lost_one(self):
        from aos.core import sync

        self.self_authored()
        self.client.data["pr"]["user"] = {"login": "someone"}
        reviews = self.client.data["reviews"]
        for number, words in enumerate(self.REVIEWS):
            with self.subTest(words=words):
                self.client.data["pr"]["head"]["sha"] = str(number) * 40
                self.call("pr", *words, actor=1)
                attempt = self.lose(*words, actor=2, posted=False)
                # The same review from a version without IDs proves nothing either.
                text = words[3] if len(words) > 2 else ""
                reviews.append(dict(reviews[-1], id=300 + len(reviews) + 1, body=text))
                inspect = ("pr", words[0], "--inspect", attempt)
                with self.assertRaisesRegex(Failure, "UNCERTAIN"):
                    self.call(*inspect, actor=2)
                self.assertFalse(self.one(f"SELECT count(*) FROM workflow WHERE operation='{attempt}'"))
                self.adapter.execute(sync.latest(self.db, attempt), 2)
                receipt = self.call(*inspect, actor=2)
                self.assertEqual((receipt["status"], receipt["url"]), ("confirmed", reviews[-1]["html_url"]))

    def test_attempt_without_an_id_is_still_inspected(self):
        from aos.core import verdicts

        self.self_authored()
        self.client.data["pr"]["user"] = {"login": "someone"}
        for number, words in enumerate(self.REVIEWS):
            with self.subTest(words=words):
                self.client.data["pr"]["head"]["sha"] = str(number) * 40
                # v0.10.1 stored and published the text of these reviews unchanged.
                with patch.object(verdicts, "stamp", lambda verdict, seat, op, body, **_: body):
                    attempt = self.lose(*words, actor=1)
                row = self.client.data["reviews"][-1]
                self.assertNotIn("aos:review", row["body"])
                receipt = self.call("pr", words[0], "--inspect", attempt, actor=1)
                self.assertEqual((receipt["status"], receipt["url"]), ("confirmed", row["html_url"]))

    def test_empty_approval_publishes_a_visible_word(self):
        self.self_authored()
        self.client.data["pr"]["user"] = {"login": "someone"}
        for number, body in enumerate(((), ("--body", " \n"))):
            self.client.data["pr"]["head"]["sha"] = str(number) * 40
            receipt = self.call("pr", "approve", "12", *body, actor=1)
            self.assertEqual(self.client.data["reviews"][-1]["body"],
                             f"Approved.\n\n<!-- aos:review-id {receipt['attempt']} -->")

    def test_marker_never_changes_the_verdict_of_native_and_plain_reviews(self):
        from aos.adapters.github import normalize
        from aos.core import verdicts

        for verdict, state in (("approved", "APPROVED"), ("changes_requested", "CHANGES_REQUESTED"),
                               ("commented", "COMMENTED")):
            # A quoted request stays text, also at the top of a plain comment.
            for text in ("", "Text", self.marked()):
                body = verdicts.stamp(verdict, "s" + "1" * 32, "3" * 32, text, native=True)
                self.assertNotIn(verdicts.MARK, body)
                for actual in {state, "COMMENTED", "DISMISSED"}:
                    with self.subTest(verdict=verdict, text=text, state=actual):
                        facts = normalize(self.source, "101/pr/102", "reviews", dict(
                            self.client.data["reviews"][0], author_association="OWNER",
                            body=body, state=actual)).facts
                        self.assertEqual(facts["state"], actual)
                        self.assertNotIn("seat", facts)

    def test_late_inspection_keeps_the_order_of_one_seat(self):
        self.self_authored()
        review = self.call("board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.call("seat", "start", "reviewer", "--assignment", review, actor=1)
        change = ("request-changes", "12", "--body", "Fix")
        for author, approve in (
            ("Sample", ("review", "12", "--approve-comment", "--body", "Checked")),
            ("someone", ("approve", "12")),
        ):
            self.client.data["pr"]["user"] = {"login": author}
            for first, second, opened in ((approve, change, 1), (change, approve, 0)):
                with self.subTest(author=author, first=first[0]):
                    self.db.execute("DELETE FROM workflow WHERE category='review'")
                    self.db.execute("UPDATE assignments SET status='claimed' WHERE id=?", (review,))
                    attempt = self.lose(*first, actor=1)
                    self.call("pr", *second, actor=1)
                    self.call("pr", first[0], "--inspect", attempt, actor=1)
                    self.assertEqual(len(self.requests()), opened)
                    status = self.db.execute(
                        "SELECT status FROM assignments WHERE id=?", (review,)).fetchone()[0]
                    self.assertEqual(status, "claimed" if opened else "done")
                    if opened:
                        # The older approval is not reused, so the seat can close its request.
                        posted = len(self.client.data["reviews"])
                        self.call("pr", *approve, actor=1)
                        self.assertEqual(len(self.client.data["reviews"]), posted + 1)
                        self.assertEqual(self.requests(), [])

    def test_late_signoff_on_an_old_head_leaves_the_review_open(self):
        self.self_authored()
        review = self.call("board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.call("seat", "start", "reviewer", "--assignment", review, actor=1)
        attempt = self.lose("review", "12", "--approve-comment", "--body", "Checked", actor=1)
        self.client.data["pr"]["head"]["sha"] = "c" * 40
        self.scan()
        self.call("pr", "request-changes", "12", "--body", "Fix", actor=1)
        self.call("pr", "review", "--inspect", attempt, actor=1)
        status = self.db.execute("SELECT status FROM assignments WHERE id=?", (review,)).fetchone()[0]
        self.assertEqual(status, "claimed")

"""GitHub workflow examples use a fake transport and real operation transactions."""

import tempfile
import unittest
from pathlib import Path

from aos.core.api import Caller, Refused
from aos.plugins.issues.brief import brief
from aos.plugins.issues.github import dispatch, publish
from aos.plugins.issues.recovery import recover
from aos.sdk import connect
from tests.integration.test_scheduler import HEAD, Forge


class Pulls(Forge):
    first = False
    row = None
    posts = 0
    drop = False
    tip = HEAD
    comments = 1

    def issue(self, number):
        return {
            "number": number,
            "url": f"https://api.github.com/repos/{self.repo}/issues/{number}",
            "title": "Test",
            "body": "Read",
            "state": "open",
            "labels": [],
            "comments": self.comments,
        }

    def api(self, path, body=None):
        if path == "graphql" and "branch" in body["variables"]:
            rows = {"nodes": [], "totalCount": 0}
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": self.repo,
                        "object": {"oid": HEAD, "associatedPullRequests": rows},
                        "pullRequests": {"totalCount": 1, "nodes": [{"number": 7}]}
                        if self.row
                        else rows,
                    }
                }
            }
        if path == "graphql":
            data = super().api(path, body)
            page = data["data"]["repository"]["pullRequests"]
            if not self.row:
                page.update(nodes=[], totalCount=0)
            else:
                page["nodes"][0].update(
                    number=7,
                    body=self.row["body"],
                    closingIssuesReferences={"totalCount": 0, "nodes": []},
                )
            return data
        if path == "user":
            return {"login": "alice"}
        if path.endswith("/branches/feature"):
            return {"name": "feature", "commit": {"sha": self.tip}}
        if path.endswith("/pulls"):
            self.posts += 1
            repo = {"full_name": self.repo}
            self.row = {
                **body,
                "number": 7,
                "url": f"https://api.github.com/repos/{self.repo}/pulls/7",
                "user": {"login": "alice"},
                "state": "open",
                "head": {"ref": "feature", "sha": HEAD, "repo": repo},
                "base": {"ref": "main", "repo": repo},
                "labels": [],
                "changed_files": 1,
            }
            if self.drop:
                raise OSError("lost reply")
            return self.row
        if "/pulls?state=all" in path:
            return [self.row] if self.row else []
        if "/comments?" in path:
            return [{"id": 1, "user": {"login": "alice"}, "body": "Hello"}]
        if path.endswith("/pulls/7"):
            return self.row
        if "/files?" in path:
            return [{"status": "added", "filename": "example.py"}]
        raise AssertionError(path)


class Issues(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.op = self.enterContext(connect(self.path))
        self.d = self.bind(self.op, "director", "d")
        self.o = self.bind(self.d, "owner", "o")
        self.forge = Pulls()
        self.claim = {"issue": 42, "request": "task", "owner": "o", "terminal": "build"}
        self.params = {
            "issue": 42,
            "request": "task",
            "head": HEAD,
            "branch": "feature",
            "title": "Title",
            "body": "Details",
            "base": "main",
            "refs": False,
            "publish": True,
        }

    def bind(self, parent, role, seat):
        execution = "run-" + seat
        result = parent.call(
            "seat.bind",
            {
                "seat": seat,
                "execution": execution,
                "parent": None if parent is self.op else parent.caller.seat,
                "role": role,
                "identity": seat,
                "route": execution,
                "routing_verified": True,
            },
        )
        self.assertEqual(result.code, "committed")
        return self.enterContext(connect(self.path, Caller(seat, execution)))

    def setup_claim(self):
        result = dispatch(self.d, self.forge, "issue.claim", self.claim)
        self.assertEqual(result.data.get("phase"), "dispatched", result)
        self.o.store.production = True
        self.o.store.repository = self.forge.repo

    def test_exclusive_claim_link_and_read_only_inspection(self):
        self.assertEqual(
            self.d.call("issue.claim", self.claim).code, "provider_required"
        )
        self.setup_claim()
        rival = self.bind(self.d, "owner", "rival")
        other = {**self.claim, "owner": "rival", "request": "other"}
        self.assertEqual(
            dispatch(self.d, self.forge, "issue.claim", other).code, "scheduler.overlap"
        )
        self.assertEqual(rival.call("issue.inspect", {"issue": 42}).exit_code, 1)
        self.forge.row = {"body": "Refs #42"}
        args = {
            "issue": 42,
            "request": "task",
            "pr": 7,
            "branch": "feature",
            "head": "b" * 40,
        }
        self.assertEqual(
            dispatch(self.o, self.forge, "issue.link", args).code, "issue.link_changed"
        )
        self.assertEqual(
            dispatch(self.o, self.forge, "issue.link", {**args, "head": HEAD}).data[
                "prs"
            ],
            [7],
        )
        self.assertEqual(
            self.o.call("issue.inspect", {"issue": 42}).data["linked"], [7]
        )
        self.assertEqual(self.forge.posts, 0)

    def test_unknown_result_reconciles_exact_draft_once(self):
        self.setup_claim()
        self.forge.drop = True
        with self.assertRaises(OSError):
            publish(self.o, self.forge, **self.params)
        self.assertTrue(self.o.call("issue.inspect", {"issue": 42}).data["pending"])
        self.assertEqual(
            self.d.call("scheduler.release", {"owner": "o", "request": "task"}).code,
            "scheduler.effects_open",
        )
        self.assertEqual(
            publish(self.o, self.forge, **{**self.params, "title": "Changed"}).code,
            "issue.intent_reused",
        )
        self.forge.row["user"]["login"] = "other"
        with self.assertRaisesRegex(Refused, "unverified_destination"):
            publish(self.o, self.forge, **self.params)
        self.forge.row["user"]["login"] = "alice"
        for _ in range(2):
            result = publish(self.o, self.forge, **self.params)
            self.assertEqual(result.data.get("phase"), "done", result)
        self.assertEqual(self.forge.posts, 1)
        self.assertEqual(
            self.o.call("scheduler.status", {"owner": "o"}).data["prs"], [7]
        )
        self.assertIsNone(self.o.call("issue.inspect", {"issue": 42}).data["pending"])
        path = Path(brief(self.path, self.forge, "pr", 7)["file"])
        self.assertIn("example.py", path.read_text())

    def test_explicit_gate_and_hold(self):
        with self.assertRaisesRegex(Refused, "managed_publish_required"):
            publish(self.o, self.forge, **self.params)
        self.setup_claim()
        with self.assertRaisesRegex(Refused, "managed_publish_required"):
            publish(self.o, self.forge, **{**self.params, "publish": False})
        self.forge.tip = "b" * 40
        with self.assertRaisesRegex(Refused, "branch_changed"):
            publish(self.o, self.forge, **self.params)
        self.forge.tip = HEAD
        self.op.call("control.hold", {"issue": 42, "token": "t"})
        self.assertEqual(publish(self.o, self.forge, **self.params).code, "issue_held")
        self.assertEqual(self.forge.posts, 0)

    def test_brief_rejects_short_page_without_replacing_file(self):
        path = Path(brief(self.path, self.forge, "issue", 42)["file"])
        self.assertIn("Hello", path.read_text())
        self.forge.comments = 2
        with self.assertRaisesRegex(Refused, "incomplete_brief"):
            brief(self.path, self.forge, "issue", 42)
        self.assertIn("Hello", path.read_text())

    def test_operator_absence_recovery_needs_fence_and_empty_destination(self):
        self.setup_claim()
        self.forge.drop = True
        with self.assertRaises(OSError):
            publish(self.o, self.forge, **self.params)
        marker = self.o.call("issue.inspect", {"issue": 42}).data["pending"]
        self.op.store.production = True
        self.op.store.repository = self.forge.repo
        evidence = {"issue": 42, "marker": marker, "execution": "run-o"}
        self.assertEqual(
            recover(self.op, self.forge, **evidence).code, "issue.shutdown_required"
        )
        begin = {"seat": "o", "execution": "run-o", "transfer": "repair"}
        self.assertEqual(
            self.d.call("handoff.begin", {**begin, "reason": "unavailable"}).exit_code,
            0,
        )
        disable = {
            **begin,
            "receiver_disabled": True,
            "evidence": "shutdown-1",
            "successor": "new-o",
            "route": "new-route",
            "routing_verified": True,
            "claim_sha256": "a" * 64,
        }
        result = self.d.call("handoff.disable", disable)
        self.assertEqual(result.exit_code, 0, result)
        with self.assertRaisesRegex(Refused, "absence_unverified"):
            recover(self.op, self.forge, **evidence)
        self.forge.row = None
        result = recover(self.op, self.forge, **evidence)
        self.assertEqual(result.data.get("phase"), "absent", result)
        self.assertEqual(self.forge.posts, 1)
        self.assertIsNone(self.op.call("issue.inspect", {"issue": 42}).data["pending"])

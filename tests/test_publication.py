import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aos.adapters import test_evidence as fmt
from aos.adapters.fake import Fake
from aos.adapters.github import APIError, Github
from tests.test_broker import HEAD, RUN, TREE, choose


class Wire:
    def __init__(self):
        self.comments, self.statuses, self.writes = [], [], []
        self.head, self.lose = HEAD, None
        self.state, self.reads, self.fail_read = "open", 0, None

    def __call__(self, path, method="GET", data=None, **kwargs):
        if method == "GET":
            if path == "repos/acme/app":
                return dict(id=1)
            if path.endswith("/pulls/12"):
                return dict(head=dict(sha=self.head), state=self.state)
            if "/comments?" in path:
                self.reads += 1
                if self.reads == self.fail_read:
                    raise APIError()
                return self.comments
            if "/statuses?" in path:
                return self.statuses
            raise AssertionError(path)
        self.writes.append((method, path))
        user = dict(login="Me")
        if "comments" in path:
            item = dict(data, user=user, id=1, html_url="https://example.invalid/1")
            if method == "PATCH":
                self.comments[-1] = item
            else:
                self.comments.append(item)
        else:
            item = dict(data, creator=user)
            self.statuses.insert(0, item)
        if len(self.writes) == self.lose:
            raise APIError()
        return item


class Publication(unittest.TestCase):
    def setUp(self):
        self.client = Wire()
        self.github = Github(None, client=self.client)
        self.row = choose(RUN)["records"][0]

    def attempt(self, *records):
        checks = [dict(context="test-broker/"+r["suite"], state="success") for r in records]
        params = dict(mode="verified", records=records, checks=checks)
        return SimpleNamespace(intent=json.dumps(dict(
            kind="pr tests publish", topic="pr:acme/app#12", repo="acme/app",
            repo_id=1, head=HEAD, account="me", params=params)))

    def test_publish_repeat(self):
        op = self.attempt(self.row, self.row | dict(suite="lint"))
        result = self.github.execute(op, 3)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(len(self.client.statuses), 2)
        self.assertEqual(len(self.client.comments), 1)
        self.assertIn("unchanged", self.github.execute(op, 3).proof)
        self.assertEqual(len(self.client.writes), 3)
        self.assertEqual(self.github.inspect_action(op).status, "confirmed")
        self.assertEqual(self.client.statuses[0]["target_url"], result.url)

    def test_closed_and_final_read(self):
        op = self.attempt(self.row)
        fake = Fake(Path(self.enterContext(tempfile.TemporaryDirectory())))
        for state in ("closed", "merged"):
            self.client.state = state
            fake.control.write_text(state)
            for adapter in (fake, self.github):
                outcome = adapter.execute(op, 3)
                self.assertEqual((outcome.status, outcome.proof), ("rejected", "PR " + state))
        self.assertFalse(self.client.writes)
        self.client.state = "open"
        self.assertEqual(self.github.execute(op, 3).status, "confirmed")
        self.client.fail_read = self.client.reads + 2
        self.assertEqual(self.github.execute(op, 3).status, "uncertain")
        self.assertEqual(len(self.client.writes), 2)

    def test_history(self):
        old = [self.row | dict(head=TREE, run=str(i)) for i in range(3)]
        self.client.comments.append(dict(id=1, user=dict(login="me"), html_url="url",
                                         body=fmt.render(old, "acme/app", 12)))
        self.assertEqual(self.github.execute(self.attempt(self.row), 3).status, "confirmed")
        self.assertEqual(self.client.writes[0][0], "PATCH")
        rows = fmt.parse(self.client.comments[0]["body"], "acme/app", 12)
        self.assertEqual([r["run"] for r in rows], ["L1","2","1"])

    def test_refusals(self):
        op = self.attempt(self.row)
        self.client.head = TREE
        self.assertEqual(self.github.execute(op, 3).status, "rejected")
        self.client.head = HEAD
        comment = dict(id=1, user=dict(login="me"), html_url="url", body=fmt.HEADER)
        self.client.comments.append(comment)
        self.assertIn("cannot safely edit", self.github.execute(op, 3).proof)
        comment["body"] = fmt.render([self.row | dict(result="failed")], "acme/app", 12)
        self.assertIn("conflicting records", self.github.execute(op, 3).proof)
        self.assertFalse(self.client.writes)
        comment["user"]["login"] = "someone"
        self.assertEqual(self.github.execute(op, 3).status, "confirmed")
        self.assertEqual(self.client.writes[0][0], "POST")
        self.assertEqual(len(self.client.comments), 2)

    def test_stale(self):
        newer = self.row | dict(run="Z", result="failed")
        self.client.comments.append(dict(id=1, user=dict(login="me"), html_url="url",
                                         body=fmt.render([newer], "acme/app", 12)))
        self.assertIn("newer run Z", self.github.execute(self.attempt(self.row), 3).proof)
        incoming = [self.row | dict(run=k) for k in ("ZZ", "Y", "X")]
        self.assertIn("outside the newest three", self.github.execute(self.attempt(*incoming), 3).proof)
        self.assertFalse(self.client.writes)

    def test_lost(self):
        op = self.attempt(self.row)
        for adapter in (self.github, Fake(Path(self.enterContext(tempfile.TemporaryDirectory())))):
            self.assertEqual(adapter.inspect_action(op).status, "absent")
            self.client.lose = 1
            if isinstance(adapter, Fake):
                adapter.control.write_text("lost")
            self.assertEqual(adapter.execute(op, 3).status, "uncertain")
            partial = adapter.inspect_action(op)
            self.assertEqual(partial.status, "absent")
            self.assertIn("partial", partial.proof)
            self.client.lose = 2
            self.assertEqual(adapter.execute(op, 3).status, "uncertain")
            self.assertEqual(adapter.inspect_action(op).status, "confirmed")
            self.assertIn("unchanged", adapter.execute(op, 3).proof)
        self.assertEqual(len(self.client.writes), 2)

    def test_format(self):
        row = self.row | dict(total=3, passed=3, failed=0, skipped=0, seat="@owl-3", run="x--y|@")
        body = fmt.render([row], "acme/app", 12)
        self.assertIn("x%2D%2Dy%7C%40", body)
        self.assertEqual(fmt.parse(body, "acme/app", 12), [row])
        for token in ("extra=x", "run=again", "suite=<", "suite=>", "suite=a b",
                      "total=2", "v=2"):
            old = {"suite":"suite=unit", "v":"v=1", "total":"total=3"}.get(token.split("=")[0])
            bad = body.replace(old, token) if old else body.replace("suite=unit", "suite=unit " + token)
            with self.assertRaises(ValueError):
                fmt.parse(bad, "acme/app", 12)
        self.assertEqual(len(fmt.description(row | dict(run="x"*128))), 140)

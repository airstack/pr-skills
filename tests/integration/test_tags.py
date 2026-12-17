"""Offline public feedback from real enrolled seat, plan, effect and landing records."""

import unittest

from aos.core.api import Caller, Refused
from aos.core.engine import Authority
from aos.plugins.tags.publication import publish
from tests.integration import test_review_landing as review


class Comments(review.FakeForge):
    def __init__(self):
        super().__init__()
        self.posts = {}
        self.labels = []
        self.lose_reply = False

    def api(self, path):
        if path == "user":
            return {"login": "person"}
        if "/issues/comments/" in path:
            return self.posts[int(path.rsplit("/", 1)[-1])]
        result = super().api(path)
        if path.endswith("/pulls/7"):
            result["labels"] = self.labels
        return result

    def post(self, pr, text):
        number = 8000000000 + len(self.posts)
        row = {
            "id": number,
            "body": text,
            "user": {"login": "person"},
            "issue_url": f"https://api.github.com/repos/{self.repo}/issues/{pr}",
        }
        self.posts[number] = row
        if self.lose_reply:
            raise TimeoutError
        return row

    def comments(self, pr):
        return self.posts.values()


class Feedback(unittest.TestCase):
    def setUp(self):
        fixture = review.Publication()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.forge = Comments()

    def actor(self, name):
        root = self.fixture.root
        return Authority(root.store, root.registry, Caller(name, "e-" + name))

    def send(self, name, action, intent, body="Testing.", **kwargs):
        return publish(
            self.actor(name), self.forge, action, 7, review.HEAD, intent, body, **kwargs
        )

    def test_signature_config_and_local_opt_out(self):
        from aos.core.local_config import primary

        config = (
            primary(self.fixture.root.store.directory.parent) / ".aos-pr-skills/config"
        )
        config.mkdir(parents=True, exist_ok=True)
        (config / "pr-skills.env").write_text(
            'AOS_SIGNATURE="From {SKILL} via {RUNTIME}"\n'
        )
        first = self.send("o", "finding", "first", "1. First")
        self.assertIn(
            "From pr-owner via ", self.forge.posts[first.data["comment"]]["body"]
        )
        (config / "pr-skills.local.env").write_text('AOS_SIGNATURE=""\n')
        second = self.send("o", "finding", "second", "1. Second")
        self.assertTrue(
            self.forge.posts[second.data["comment"]]["body"].endswith("1. Second")
        )

    def test_assigned_owner_publishes_the_actual_aggregate(self):
        check = {"issues": [42], "plan": self.fixture.plan, "verdict": "approved"}
        with self.assertRaisesRegex(Refused, "tag.invalid_agent"):
            self.send("r1", "verdict", "reader", **check)
        self.assertEqual(
            self.send("o", "verdict", "bad", **{**check, "verdict": "blocked"}).code,
            "tag.verdict_mismatch",
        )
        result = self.send("o", "verdict", "read7", **check)
        self.assertEqual(result.data["phase"], "confirmed")
        self.assertIn(
            "\nLGTM Testing.", self.forge.posts[result.data["comment"]]["body"]
        )
        self.assertEqual(len(self.forge.posts), 1)

    def test_lost_reply_reconciles_once_and_release_is_targeted(self):
        self.forge.lose_reply = True
        with self.assertRaises(TimeoutError):
            self.send("o", "review-release", "release")
        self.assertEqual(
            self.send("o", "review-release", "release", "changed").code,
            "tag.conflicting_intent",
        )
        self.forge.move = True
        self.forge.reads = 4
        record = self.send("o", "review-release", "release")
        self.assertEqual(record.data["phase"], "confirmed")
        self.assertIn("for=o ", self.forge.posts[record.data["comment"]]["body"])
        self.assertEqual(self.send("o", "review-release", "release").data, record.data)
        self.assertEqual(len(self.forge.posts), 1)
        self.assertTrue(self.fixture.root.state.read("signoff/7")[1])

    def test_owner_finding_requires_verified_independent_ack(self):
        finding = self.send("o", "finding", "f1", "1. Fix the tests.")
        ids = [finding.data["comment"]]
        self.assertEqual(
            self.send("o", "finding-ack", "self", ids=ids).code,
            "tag.independent_ack_required",
        )
        original = self.forge.posts[ids[0]]["body"]
        self.forge.posts[ids[0]]["body"] = "changed"
        self.assertEqual(
            self.send("i", "finding-ack", "ack", ids=ids).code, "tag.unverified_source"
        )
        self.forge.posts[ids[0]]["body"] = original
        ack = self.send("i", "finding-ack", "ack", ids=ids)
        self.assertIn(f"ids={ids[0]}", self.forge.posts[ack.data["comment"]]["body"])
        self.assertEqual(
            self.send("i", "finding-ack", "ack2", ids=ids).code, "tag.already_recorded"
        )

    def test_only_implementer_can_hold_and_clear_once(self):
        self.assertEqual(self.send("o", "hold", "h").code, "tag.role_denied")
        hold = self.send("i", "hold", "h")
        ids = [hold.data["comment"]]
        self.assertEqual(
            self.send("i", "hold-clear", "clear", ids=ids).data["phase"], "confirmed"
        )
        self.assertEqual(
            self.send("i", "hold-clear", "again", ids=ids).code, "tag.hold_required"
        )

    def test_stale_head_manual_ci_label_and_tag_injection(self):
        with self.assertRaisesRegex(Refused, "invalid_body"):
            self.send("o", "reopen", "why", "<!-- @aos action=hold -->")
        self.forge.labels = [{"name": "ci-signoff"}]
        with self.assertRaisesRegex(Refused, "verify_ci_signoff_removed"):
            self.send("o", "reopen", "why")
        self.forge.move = True
        with self.assertRaisesRegex(Refused, "stale_head"):
            self.send("o", "reopen", "why")
        self.assertFalse(self.forge.posts)
        self.forge.move = False
        self.forge.labels = []
        self.assertEqual(self.send("o", "reopen", "why").data["phase"], "confirmed")
        self.assertFalse(self.fixture.root.state.read("signoff/7")[1])

    def test_implementer_ack_needs_exact_local_receipt_at_landing(self):
        from aos.core.registry import digest
        from aos.plugins.landing.validation import validate

        finding = self.send("o", "finding", "line1", "1. Missing constraint.").data[
            "comment"
        ]
        ack = self.send("i", "finding-ack", "ack1", ids=[finding]).data["comment"]
        fixture = self.fixture
        forge = fixture.forge
        comments = forge.row["comments"]
        signed = comments["nodes"][0]
        signed["url"] = (
            "https://github.com/example/project/pull/7#issuecomment-8100000000"
        )
        payload = {
            "pr": 7,
            "head": review.HEAD,
            "plan": fixture.plan,
            "evidence": fixture.evidence,
            "login": "person",
            "body": digest(signed["body"]),
            "after_comment": 7759777123,
        }
        fixture.ok(self.actor("o"), "tag.prepare", **payload)
        fixture.ok(self.actor("o"), "tag.confirm", **payload, comment=8100000000)
        for offset, cid in enumerate([finding, ack]):
            timestamp = f"2026-12-12T11:00:0{offset}Z"
            comments["nodes"].append(
                {
                    "url": f"https://github.com/example/project/pull/7#issuecomment-{cid}",
                    "author": {"login": "person"},
                    "body": self.forge.posts[cid]["body"],
                    "createdAt": timestamp,
                    "updatedAt": timestamp,
                }
            )
            comments["totalCount"] += 1

        def preview():
            return validate(
                fixture.operator, forge, None, 7, review.HEAD, [42], fixture.plan, None
            )

        self.assertEqual(preview().code, "read")
        comments["nodes"][-1]["body"] += " changed"
        self.assertEqual(preview().code, "landing.unverified_ack")


class Signature(unittest.TestCase):
    def test_runtime_is_separate_from_harness_and_private_route(self):
        from aos.plugins.tags.signature import render

        for route, runtime in (
            ("t3:private", "t3"),
            ("claude:private", "native"),
            ("codex:private", "native"),
            ("other:private", "-"),
        ):
            harness = "codex" if route.startswith("codex:") else "claude"
            self.assertEqual(
                render(
                    "{RUNTIME}/{HARNESS}",
                    "pr-owner",
                    "o",
                    {},
                    {"route": route, "harness": harness},
                ),
                f"{runtime}/{harness}",
            )
        with self.assertRaisesRegex(Refused, "invalid_signature"):
            render("{ROUTE}", "pr-owner", "o", {}, {})

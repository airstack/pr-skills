"""Offline public feedback from real enrolled seat, plan, effect and landing records."""

import subprocess
import unittest
from unittest.mock import patch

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
        self.policy = {}
        self.enterContext(
            patch(
                "aos.plugins.tags.signature.trusted", return_value=(".aos", self.policy)
            )
        )
        self.fixture = fixture
        self.forge = Comments()

    def actor(self, name):
        root = self.fixture.root
        return Authority(root.store, root.registry, Caller(name, "e-" + name))

    def send(self, name, action, intent, body="Testing.", **kwargs):
        return publish(
            self.actor(name), self.forge, action, 7, review.HEAD, intent, body, **kwargs
        )

    def test_signature_config_and_opt_out(self):
        self.policy["signatures"] = {"footer": "From {SKILL} via {RUNTIME}"}
        first = self.send("o", "finding", "first", "1. First")
        self.assertIn(
            "From pr-owner via ", self.forge.posts[first.data["comment"]]["body"]
        )
        self.policy["signatures"]["footer"] = ""
        second = self.send("o", "finding", "second", "1. Second")
        self.assertTrue(
            self.forge.posts[second.data["comment"]]["body"].endswith("1. Second")
        )

    def test_round_start_is_signed_and_reconciled_once(self):
        from aos.plugins.landing.preflight import _tag

        scope = {"issues": [42], "plan": self.fixture.plan}
        self.forge.lose_reply = True
        with self.assertRaises(TimeoutError):
            self.send("o", "round-start", "start7", **scope)
        receipt = self.send("o", "round-start", "start7", **scope)
        self.assertEqual(receipt.data["phase"], "confirmed")
        self.assertEqual(len(self.forge.posts), 1)
        body = self.forge.posts[receipt.data["comment"]]["body"]
        self.assertTrue(body.endswith("– From pr-owner | o"))
        tag = _tag(body)
        self.assertEqual(tag["plan"], self.fixture.plan)
        self.assertEqual(tag["head"], review.HEAD)
        self.assertEqual(tag["contributors"].split(","), ["reviewer::::"] * 3)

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
        from aos.plugins.scoped.signature import render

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


class Attribution(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        import msgspec

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name)
        config = home / ".aos/config"
        config.mkdir(parents=True)
        self.shared = config / "config.jsonc"
        self.home = home
        self.git("init", "-q")
        self.trust("{}")
        self.seat = "s-" + "a" * 24
        run = {
            "route": "t3:private-thread",
            "native": "private-session",
            "alias": "private-machine",
            "harness": "claude",
            "model": "claude-opus-5-5",
            "effort": "medium",
        }
        self.records = {
            "execution/private-owner": run,
            "execution/private-first": run,
            "execution/private-second": run,
            "execution/private-cold": {
                "route": "codex:private-session",
                "model": "gpt-6.3-astra",
            },
            "execution/private-edit": {"model": "test:with,delimiters%"},
            "seat/editor": {"role": "implementer", "execution": "private-edit"},
            "seat/c": {"profile": "security-reader"},
            "review/7": {
                "id": "plan7",
                "readers": ["a", "b"],
                "cold": ["c"],
                "implementer": "editor",
                "bindings": {
                    "a": {"execution": "private-first"},
                    "b": {"execution": "private-second"},
                    "c": {"execution": "private-cold"},
                },
                "results": {"a": "approved", "b": "blocked"},
            },
            "tag/contributors/7": {
                "private-first": "reviewer",
                "private-earlier": "reviewer",
            },
            "execution/private-earlier": {"model": "earlier-model"},
        }

        def read(key):
            return (0, msgspec.json.encode(self.records.get(key, {})))

        self.authority = SimpleNamespace(
            store=SimpleNamespace(directory=home / ".git/aos"),
            caller=Caller(self.seat, "private-owner"),
            state=SimpleNamespace(read=read),
        )

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.home,
            check=True,
            capture_output=True,
        )

    def trust(self, raw):
        self.shared.write_text(raw)
        self.git("add", "-f", ".aos/config/config.jsonc")
        self.git(
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "--no-gpg-sign",
            "-qm",
            "policy",
        )
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def test_local_edits_cannot_enable_disclosure(self):
        self.trust('{"signatures":{"footer":"","tagFields":[]}}')
        exposing = (
            '{"signatures":{"footer":"{MACHINE}", "tagFields":["machine","model"]}}'
        )
        self.shared.write_text(exposing)
        self.shared.with_name("config.local.jsonc").write_text(exposing)
        body = self.comment("signoff")
        self.assertTrue(body.endswith("-->"))
        self.assertNotIn("model=", body)
        self.assertNotIn("private-machine", body)
        self.git("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.assertEqual(self.comment("signoff"), body)

    def comment(self, action):
        from aos.plugins.tags.signature import attributed

        text = f"Summary.\n\n<!-- @aos action={action} agent={self.seat} skill=pr-owner v=2 -->"
        return attributed(self.authority, "pr-owner", text, 7, action)

    def test_roster_per_action_and_private_fields(self):
        from aos.plugins.landing.preflight import _tag

        start = self.comment("round-start")
        self.assertTrue(
            start.endswith("– From pr-owner | claude-opus-5-5 on medium | s-aaaaaaaa")
        )
        owner = "t3:claude:claude-opus-5-5:medium"
        readers = ["reviewer:" + owner] * 2
        self.assertEqual(_tag(start)["model"], owner)
        self.assertEqual(
            _tag(start)["contributors"].split(","),
            [*readers, "security-reader:native::gpt-6.3-astra:"],
        )
        verdict = self.comment("verdict")
        reviewed = [*readers, "implementer:::test%3Awith%2Cdelimiters%25:"]
        self.assertEqual(_tag(verdict)["contributors"].split(","), reviewed)
        signoff = self.comment("signoff")
        self.assertEqual(
            _tag(signoff)["contributors"].split(","),
            [*reviewed, "reviewer:::earlier-model:"],
        )
        self.assertNotIn("private-", start + verdict + signoff)
        self.assertNotIn("contributors=", self.comment("finding"))

    def test_independent_signature_controls_and_fixed_positions(self):
        from aos.plugins.landing.preflight import _tag

        self.trust(
            '{"signatures":{"tagFields":["effort","harness"],"contributors":true,"footer":""}}'
        )
        body = self.comment("verdict")
        self.assertTrue(body.endswith("-->"))
        self.assertEqual(_tag(body)["model"], ":claude::medium")
        self.assertIn("reviewer::claude::medium", _tag(body)["contributors"])
        self.assertNotIn("opus", body)
        self.trust(
            '{"signatures": {"tagFields": ["effort", "harness"], "contributors": false}}'
        )
        body = self.comment("signoff")
        self.assertNotIn("contributors=", body)
        self.assertIn("model=:claude::medium", body)
        self.assertNotIn("claude-opus-5-5", body)
        self.assertTrue(body.endswith("– From pr-owner | medium | s-aaaaaaaa"))
        self.trust('{"signatures": {"footer": "", "tagFields": []}}')
        for action in ("round-start", "verdict", "signoff"):
            body = self.comment(action)
            self.assertEqual(
                body,
                f"Summary.\n\n<!-- @aos action={action} agent={self.seat} skill=pr-owner v=2 -->",
            )

    def test_handoff_does_not_rewrite_the_round_on_retry(self):
        from types import SimpleNamespace

        from aos.plugins.tags.signature import remember

        ctx = SimpleNamespace(get=self.records.get, put=self.records.__setitem__)
        remember(ctx, 7, "round-start")
        original = self.comment("verdict")
        self.records["seat/editor"]["execution"] = "private-successor"
        self.records["execution/private-successor"] = {"model": "successor"}
        remember(ctx, 7, "verdict")
        self.assertEqual(original, self.comment("verdict"))
        self.assertNotIn("successor", self.comment("signoff"))
        self.records["review/7"]["id"] = "next-plan"
        self.assertIn("successor", self.comment("verdict"))
        self.assertIn("test%3Awith", self.comment("signoff"))

    def test_privacy_override_is_not_silently_ignored(self):
        self.trust('{"signatures":{"footer":"","tagFields":[]}} // private')
        body = self.comment("signoff")
        self.assertTrue(body.endswith("-->"))
        self.assertNotIn("model=", body)
        self.trust("AOS_SIGNATURE='broken")
        self.assertTrue(self.comment("signoff").endswith("-->"))
        self.assertNotIn("model=", self.comment("signoff"))

    def test_machine_only_never_exposes_managed_alias(self):
        self.trust('{"signatures":{"tagFields":["machine"],"footer":""}}')
        body = self.comment("signoff")
        self.assertNotIn("model=", body)
        self.assertNotIn("private-machine", body)

    def test_missing_evidence_and_unsupported_fields(self):
        del self.records["execution/private-owner"]
        self.assertIn(" model=::: ", self.comment("finding"))
        self.trust('{"signatures": {"tagFields": ["route"]}}')
        self.assertTrue(self.comment("signoff").endswith("-->"))
        self.assertNotIn("model=", self.comment("signoff"))

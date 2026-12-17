"""Regression probes for 0.8.x review churn and silent queue failures."""

import json
import unittest
from base64 import b64encode
from unittest.mock import patch

from click.testing import CliRunner
from msgspec.structs import replace

from aos.cli import cli
from aos.plugins.rounds.github import landing_policy, observe
from tests.integration import test_review_landing as fixture
from tests.integration import test_scheduler as lanes


class EditForge(fixture.MergeForge):
    body = "Review depth: 2 reads"
    policy = b"compiled policy"
    tip = fixture.BASE

    def api(self, path, body=None):
        if path == "graphql":
            self.signed("preview")
            return super().api(path, body)
        if path == "repos/" + self.repo:
            return {"default_branch": self.default}
        row = super().api(path)
        if path.endswith("/pulls/7"):
            row["body"] = self.body
            row["base"]["sha"] = self.tip
        if "/git/ref/heads/" in path:
            row["object"]["sha"] = self.tip
        if "/pr-review.md?" in path:
            row.update(content=b64encode(self.policy).decode(), size=len(self.policy))
        return row


class Coordination(unittest.TestCase):
    setUp = lanes.Scheduler.setUp
    bind = lanes.Scheduler.bind
    ok = lanes.Scheduler.ok
    assign = lanes.Scheduler.assign
    observe = lanes.Scheduler.observe

    def test_body_maintenance_preserves_classification_and_lane_can_inspect(self):
        self.assign()
        forge = EditForge()

        def read():
            return observe(forge, 7, [42], fixture.HEAD)

        evidence = read()
        request = {
            "pr": 7,
            "owner": "o",
            "level": "standard",
            "reads": 1,
            "cold": 0,
            "evidence": evidence,
        }
        self.assertEqual(
            self.owner.call("review.classification", {"pr": 7}).outcome, "empty"
        )
        self.assertEqual(self.lane.call("review.classify", request).code, "role_denied")
        first = self.ok(self.director, "review.classify", **request)
        self.assertTrue(first["restricted"])
        for body in ("Closes #42", "## Gates\n- unit\nRefs #42"):
            forge.body = "Review depth:  2  READS \r\n" + body
            repeat = self.director.call(
                "review.classify", {**request, "evidence": read()}
            )
            self.assertEqual(repeat.code, "unchanged")
            self.assertEqual(repeat.data, first)
        for actor in (self.lane, self.owner):
            self.assertEqual(
                self.ok(actor, "review.classification", pr=7, evidence=read())[
                    "status"
                ],
                "current",
            )
        other = self.bind(self.director, "coordinator", "other", lane="web")
        self.assertEqual(
            other.call("review.classification", {"pr": 7}).code, "review.outside_scope"
        )
        forge.body = "Review depth: 4 reads"
        self.assertEqual(
            self.ok(self.lane, "review.classification", pr=7, evidence=read())[
                "status"
            ],
            "stale",
        )
        self.observe(head="d" * 40, generation=2)
        self.assertEqual(
            self.ok(self.owner, "review.classification", pr=7)["reason"],
            "review.stale_head",
        )


class Reread(unittest.TestCase):
    setUp = fixture.ReviewLanding.setUp
    create = fixture.ReviewLanding.create
    attest = fixture.ReviewLanding.attest

    def test_only_the_same_reader_can_resolve_every_own_finding(self):
        self.create()
        self.attest("first", verdict="blocked", findings=["a", "b"])
        self.assertEqual(
            self.attest("second", resolved=["a", "b"]).code, "review.invalid_resolution"
        )
        self.attest("second", verdict="blocked", findings=["c"])
        self.assertEqual(
            self.attest("first").data["next"]["cmd"], "aos pr review attest --help"
        )
        self.assertEqual(
            self.attest("first", resolved=["a"]).code, "review.unresolved_blocker"
        )
        self.assertEqual(
            self.attest("first", resolved=["a", "b"], package="0" * 64).code,
            "review.wrong_package",
        )
        self.assertEqual(
            self.attest("first", resolved=["b", "a"]).data["status"], "blocked"
        )
        self.assertEqual(self.attest("first", resolved=["a", "b"]).code, "unchanged")
        self.assertIsNone(self.owner.store.wait("seat/cold"))
        self.assertEqual(
            self.attest("second", resolved=["c"]).data["status"], "pending"
        )
        self.assertIsNotNone(self.owner.store.wait("seat/cold"))
        self.assertEqual(self.attest("cold").data["status"], "approved")
        self.assertEqual(
            self.owner.call("review.verify", self.check).data["status"], "approved"
        )
        self.assertEqual(
            self.attest("first", verdict="blocked", findings=["x"]).code,
            "review.result_recorded",
        )

    def test_pre_read_shared_identity_refusal_has_recovery(self):
        answer = self.owner.call(
            "review.plan", {**self.plan, "readers": ["first", "alias"]}
        )
        self.assertEqual(answer.code, "review.independent_reader_required")
        self.assertEqual(answer.data["next"]["cmd"], "aos pr review plan --help")


class Policy(fixture.PublicationFixture):
    def test_cli_queue_inspection_and_policy_carry(self):
        forge = EditForge()
        forge.policy = b"review heading changed"
        opts = ["--repo", forge.repo, "--head", fixture.HEAD, "--issue", "42"]

        def invoke(path, *args):
            with (
                patch("aos.cli.lookup", return_value="node"),
                patch(path + ".GitHub", return_value=forge),
            ):
                result = CliRunner().invoke(
                    cli,
                    [
                        "--repo-root",
                        str(self.operator.store.directory.parent),
                        "--as",
                        "d",
                        "e-d",
                        "--json",
                        "pr",
                        *args,
                    ],
                    catch_exceptions=False,
                )
            self.assertEqual(result.exit_code, 0, result.output)
            return json.loads(result.stdout)["data"]

        command = "aos.plugins.landing.commands.ready"
        self.assertEqual(
            invoke(command, "landing", "ready", "--repo", forge.repo)["phase"], "stale"
        )
        observed = invoke(
            "aos.plugins.rounds.submission",
            "review",
            "classification",
            "7",
            *opts,
        )
        self.assertEqual(observed["status"], "stale")
        invoke(
            "aos.plugins.rounds.submission",
            "review",
            "classify",
            "7",
            *opts,
            "--owner",
            "o",
            "--level",
            "standard",
            "--reads",
            "1",
            "--cold",
            "0",
            "--previous",
            observed["classification"],
            "--carry-plan",
            self.plan,
            "--reviewed-policy",
            observed["observed_policy"],
        )
        self.assertEqual(
            invoke(command, "landing", "ready", "--repo", forge.repo)["phase"], "ready"
        )

    def test_policy_change_requires_explicit_checked_equivalence(self):
        forge = EditForge()
        forge.tip = "9" * 40  # Target advances while the PR merge base stays fixed.
        forge.policy = b"edited review prose"
        changed = observe(forge, 7, [42], fixture.HEAD)
        self.assertNotEqual(changed.policy, self.evidence.policy)
        check = {"pr": 7, "plan": self.plan, "head": fixture.HEAD, "evidence": changed}
        status = self.ok(self.root, "review.status", **check)
        self.assertEqual(
            (status["status"], status["reason"]), ("stale", "review.policy_changed")
        )
        policies = landing_policy(forge)
        ready = self.ok(self.root, "landing.ready", **policies)
        self.assertEqual(ready["phase"], "stale")
        self.assertEqual(
            ready["ineligible"], [{"pr": 7, "reason": "review.policy_changed"}]
        )
        lookup = self.ok(self.root, "review.classification", pr=7, evidence=changed)
        carry = {
            "pr": 7,
            "owner": "o",
            "level": "standard",
            "reads": 1,
            "cold": 0,
            "previous": lookup["classification"],
            "carry_plan": self.plan,
            "reviewed_policy": lookup["observed_policy"],
            "evidence": changed,
        }
        for overrides in (
            {"reads": 3},
            {"reviewed_policy": "0" * 64},
            {"carry_plan": "other"},
            {"evidence": replace(changed, policy_rules="0" * 64)},
            {"evidence": replace(changed, depth=("different",))},
            {"evidence": replace(changed, base="1" * 40)},
        ):
            with self.subTest(overrides=overrides):
                result = self.root.provider_call("review.classify", carry | overrides)
                self.assertEqual(result.outcome, "refused", result)
        self.assertEqual(
            self.root.provider_call("review.verify", check).code, "review.stale_inputs"
        )
        classification = self.ok(self.root, "review.classify", **carry)
        self.assertNotEqual(classification["classification"], lookup["classification"])
        self.assertEqual(
            self.root.provider_call("review.classify", carry).code, "unchanged"
        )
        self.assertEqual(
            self.ok(self.root, "review.verify", **check)["status"], "approved"
        )
        self.assertEqual(
            self.ok(self.root, "landing.ready", **policies)["phase"], "ready"
        )
        self.evidence = changed
        self.claim()

    def test_queue_surfaces_ineligible_reason(self):
        self.ok(self.operator, "control.hold", pr=7, action="merge", token="blocked")
        for op in ("landing.ready", "landing.select"):
            result = self.ok(self.root, op)
            self.assertEqual(result["phase"], "idle")
            self.assertEqual(result["ineligible"][0]["pr"], 7)
            self.assertTrue(result["ineligible"][0]["reason"])


class BuildToLand(fixture.PublicationFixture):
    terminal = "build"

    def before_signoff(self, pr, owner, scope):
        args = {"owner": "o", "request": "req", "prs": [pr]}
        old = self.root.state.read(f"review/{pr}")
        self.assertEqual(owner.call("scheduler.promote", args).code, "role_denied")
        self.assertEqual(
            self.root.call("scheduler.promote", {**args, "prs": [8]}).code,
            "scheduler.scope_changed",
        )
        self.assertEqual(
            self.root.call("scheduler.promote", {**args, "request": "stale"}).code,
            "scheduler.stale_request",
        )
        for _ in range(2):
            result = self.root.call("scheduler.promote", args)
            self.assertEqual(result.data["terminal"], "land")
        self.assertEqual(old, self.root.state.read(f"review/{pr}"))

    def test_original_attestations_still_allow_verified_landing(self):
        self.claim()
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        self.assertEqual(self.forge.put_count, 1)

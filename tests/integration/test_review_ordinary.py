"""Owner classification and the evidence needed to resume a review."""

import unittest
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.core.context import Workspace
from aos.plugins import decode
from aos.plugins.rounds.commands.classify import classify
from tests.integration import test_review_landing as reviews
from tests.integration import test_scheduler as lanes


class Ordinary(unittest.TestCase):
    setUp = lanes.Scheduler.setUp
    bind = lanes.Scheduler.bind
    ok = lanes.Scheduler.ok
    observe = lanes.Scheduler.observe
    assign = lanes.Scheduler.assign

    def test_owner_policy_and_root_protection(self):
        self.assign()
        evidence = {
            "head": reviews.HEAD,
            "base": reviews.BASE,
            "policy": "e" * 64,
            "changed": 1,
            "files": [{"path": "lib.py", "changes": 3}],
            "issues": [42],
            "depth": ["standard 2 reads, profile security-reader"],
        }
        request = {"pr": 7, "owner": "o", "evidence": evidence}
        for override in (
            {"reads": 0},
            {"level": "reports"},
            {"cold": 0},
            {"carry_plan": "old"},
        ):
            self.assertEqual(
                self.owner.call("review.classify", request | override).code,
                "review.root_ruling_required",
            )
        for risk in (
            {"urgent": True},
            {"depth": ["security"]},
            {"files": [{"path": "auth.py", "changes": 1}]},
        ):
            self.assertEqual(
                self.owner.call(
                    "review.classify", dict(request, evidence=evidence | risk)
                ).code,
                "review.root_ruling_required",
            )
        first = self.ok(self.owner, "review.classify", **request)
        self.assertEqual(
            (first["level"], first["reads"], first["cold"]), ("standard", 2, 0)
        )
        self.assertEqual(
            self.owner.call(
                "review.classify", dict(request, evidence=dict(evidence, issues=[]))
            ).code,
            "review.issues_changed",
        )
        ruling = self.ok(
            self.director,
            "review.classify",
            **request,
            level="standard",
            reads=3,
            cold=1,
            previous=first["classification"],
        )
        self.assertEqual(
            self.owner.call(
                "review.classify", dict(request, previous=ruling["classification"])
            ).code,
            "review.root_ruling_required",
        )

    def test_cli_infers_scope_and_refreshes_floor(self):
        self.assign()
        workspace = Workspace(
            self.path,
            decode,
            registry=registry,
            repository="org/repo",
            caller=self.owner.caller,
        )
        head = reviews.HEAD
        evidence = {
            "head": head,
            "base": reviews.BASE,
            "policy": "e" * 64,
            "changed": 1,
            "files": [{"path": "lib.py", "changes": 1}],
            "issues": [42],
        }
        with (
            patch(
                "aos.plugins.rounds.submission.observe", return_value=evidence
            ) as observe,
            patch("aos.plugins.rounds.submission.GitHub") as forge,
        ):
            result = CliRunner().invoke(classify, ["7", "--head", head], obj=workspace)
            self.assertEqual(result.exit_code, 0, (result.output, result.exception))
            forge.assert_called_once_with("org/repo")
            self.assertEqual(observe.call_args.args[2], [42])
            first = self.ok(self.owner, "review.classification", pr=7)
            self.assertEqual(first["cold"], 0)
            head = "c" * 40
            self.observe(head=head, generation=2)
            observe.return_value = dict(
                evidence, head=head, files=[{"path": "lib.py", "changes": 300}]
            )
            result = CliRunner().invoke(
                classify,
                ["7", "--head", head, "--previous", first["classification"]],
                obj=workspace,
            )
            self.assertEqual(result.exit_code, 0, (result.output, result.exception))
            self.assertEqual(
                self.ok(self.owner, "review.classification", pr=7)["cold"], 1
            )


class Delta(unittest.TestCase):
    setUp = reviews.ReviewLanding.setUp
    create = reviews.ReviewLanding.create
    attest = reviews.ReviewLanding.attest

    def replace(self, **changes):
        head = "f" * 40
        evidence = dict(self.evidence, head=head, **changes)
        result = self.root.call(
            "review.classify",
            dict(self.ruling, previous=self.plan["classification"], evidence=evidence),
        )
        self.assertEqual(result.code, "committed", result)
        return dict(
            self.plan,
            head=head,
            classification=result.data["classification"],
            previous=self.scope["plan"],
            package_base=reviews.HEAD,
            verified_base=reviews.HEAD,
            cold=["fresh"],
            package="a" * 64,
        )

    def test_delta_requires_returning_readers_and_new_attestations(self):
        self.create()
        for sid in ("first", "second", "cold"):
            self.assertEqual(self.attest(sid).code, "committed")
        plan = self.replace()
        for invalid in (
            {"verified_base": None},
            {"verified_base": reviews.BASE},
            {"readers": ["first", "cold"]},
        ):
            self.assertEqual(
                self.owner.call("review.plan", plan | invalid).code,
                "review.incomplete_package",
            )
        self.assertEqual(
            self.owner.call("review.plan", dict(plan, cold=["cold"])).code,
            "review.fresh_cold_reader_required",
        )
        result = self.owner.call("review.plan", plan)
        self.assertEqual(result.code, "committed", result)
        self.assertEqual(result.data["status"], "pending")
        self.assertIsNotNone(self.owner.store.wait("seat/first"))
        self.assertIsNotNone(self.owner.store.wait("seat/second"))

    def test_missing_result_requires_full_package(self):
        self.create()
        self.assertEqual(self.attest("first").code, "committed")
        plan = self.replace()
        self.assertEqual(
            self.owner.call("review.plan", plan).code, "review.incomplete_package"
        )
        self.assertEqual(
            self.owner.call(
                "review.plan", dict(plan, package_base=reviews.BASE, verified_base=None)
            ).code,
            "committed",
        )

    def test_changed_scope_requires_full_package(self):
        self.create()
        for sid in ("first", "second"):
            self.assertEqual(self.attest(sid).code, "committed")
        plan = self.replace(issues=[42, 43])
        self.assertEqual(
            self.owner.call("review.plan", plan).code, "review.incomplete_package"
        )

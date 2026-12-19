"""Run owner commands against enrolled review records and an offline forge."""

import json
import shlex
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.cli import cli
from aos.core.context import Workspace
from aos.plugins import decode
from aos.plugins.rounds.commands import review
from aos.plugins.tags.publication import publish
from tests.integration.test_review_landing import HEAD, PublicationFixture
from tests.integration.test_tags import Comments


class RoundPublication(PublicationFixture):
    def queue(self, pr, owner, readers):
        self.owner = owner
        self.readers = readers
        ruling = self.ok(
            self.root,
            "review.classify",
            pr=pr,
            owner="o",
            evidence=self.evidence,
            level="standard",
            reads=2,
            cold=0,
        )
        self.forge_comments = Comments()
        self.workspace = Workspace(
            owner.store.directory,
            decode,
            registry=registry,
            managed=True,
            caller=owner.caller,
            repository=self.forge_comments.repo,
            node="node",
            lookup=lambda repo: "node",
        )
        self.package = owner.store.directory.parent / "package.md"
        self.package.write_text(
            f"# Review package: PR #7 {self.evidence.base}..{HEAD}\n## Diff\nprivate-package\n"
        )
        self.plan_args = [
            "plan",
            "7",
            "--head",
            HEAD,
            "--classification",
            ruling["classification"],
            "--reader",
            "r1",
            "--reader",
            "r2",
            "--cold",
            "r3",
            "--cold-package",
            str(self.package),
            "--implementer",
            "i",
            "--package",
            str(self.package),
        ]
        return self.command(self.plan_args)["plan"]

    def command(self, args, exit_code=0):
        with (
            patch(
                "aos.plugins.rounds.publication.GitHub",
                return_value=self.forge_comments,
            ),
            patch(
                "aos.plugins.rounds.submission.GitHub", return_value=self.forge_comments
            ),
        ):
            result = CliRunner().invoke(review, args, obj=self.workspace)
        self.assertEqual(result.exit_code, exit_code, (result.output, result.exception))
        return json.loads(result.output)["data"]

    def check_args(self, name):
        return [
            name,
            "7",
            "--head",
            HEAD,
            "--repo",
            self.forge_comments.repo,
            "--plan",
            self.plan,
            "--issue",
            "42",
        ]

    def complete(self, block=False):
        from hashlib import sha256

        for index, reader in enumerate(self.readers[:2] if block else self.readers):
            blocked = block and index == 0
            self.ok(
                reader,
                "review.attest",
                pr=7,
                head=HEAD,
                plan=self.plan,
                package=sha256(self.package.read_bytes()).hexdigest(),
                verdict="blocked" if blocked else "approved",
                findings=["private-finding"] if blocked else [],
            )

    def test_dry_run_skips_all_publication_paths(self):
        for args in [
            self.plan_args,
            self.check_args("status"),
            self.check_args("verify"),
        ]:
            with (
                self.subTest(route=args[0]),
                patch("aos.core.context.Store", side_effect=AssertionError),
            ):
                result = CliRunner().invoke(
                    cli, ["--dry-run", "--json", "pr", "review", *args, "--publish"]
                )
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(json.loads(result.stdout)["execution"], "skipped")

    def test_round_recovery_and_same_verdict_through_both_routes(self):
        self.enterContext(
            patch("aos.plugins.tags.signature.trusted", return_value=(".aos", {}))
        )
        forge = self.forge_comments
        self.assertFalse(forge.posts)
        forge.lose_reply = True
        failed = self.command([*self.plan_args, "--publish"], 2)
        retry = shlex.split(failed["next_command"])
        self.assertEqual(retry[:3], ["aos", "pr", "review"])
        forge.lose_reply = False
        recovered = self.command(retry[3:])
        self.assertEqual(recovered["publication"]["phase"], "confirmed")
        self.complete()
        for name in ("status", "verify"):
            self.command(self.check_args(name))
        self.assertEqual(len(forge.posts), 1)
        forge.lose_reply = True
        failed = self.command([*self.check_args("verify"), "--publish"], 2)
        retry = shlex.split(failed["next_command"])
        confirmed = self.command(retry[3:])
        self.assertEqual(
            self.command([*self.check_args("verify"), "--publish"])["publication"],
            confirmed["publication"],
        )
        self.assertEqual(len(forge.posts), 2)
        start, verdict = [row["body"] for row in forge.posts.values()]
        self.assertIn("action=round-start", start)
        self.assertIn("LGTM", verdict)
        for text in (start, verdict):
            self.assertIn("contributors=", text)
            self.assertIn(f"plan={self.plan}", text)
            self.assertIn(f"head={HEAD}", text)
            self.assertNotIn("private-package", text)

    def test_missing_remote_evidence_never_reposts(self):
        forge = self.forge_comments
        self.complete()
        forge.lose_reply = True
        args = ["status", "7", "--head", HEAD, "--plan", self.plan, "--publish"]
        failed = self.command(args, 2)
        forge.lose_reply = False
        forge.posts.clear()
        retry = shlex.split(failed["next_command"])[3:]
        missing = self.command(retry, 1)
        self.assertEqual(
            missing["publication"]["intent"], failed["publication"]["intent"]
        )
        self.assertFalse(forge.posts)

    def test_delta_requires_verified_ancestry(self):
        from aos.core.api import Refused

        delta_base = "d" * 40
        self.package.write_text(
            f"# Review package: PR #7 {delta_base}..{HEAD}\n## Diff\nprivate-delta\n"
        )
        with patch(
            "aos.plugins.rounds.commands.plan.git",
            return_value=self.evidence.base.encode(),
        ) as git:
            result = CliRunner().invoke(review, self.plan_args, obj=self.workspace)
        self.assertIsInstance(result.exception, Refused)
        self.assertEqual(str(result.exception), "review.incomplete_package")
        self.assertEqual(
            git.call_args.args[1:],
            ("--no-replace-objects", "merge-base", delta_base, HEAD),
        )

    def test_blocked_verdict_references_only_verified_public_findings(self):
        self.complete(block=True)
        forge = self.forge_comments
        finding = publish(
            self.owner, forge, "finding", 7, HEAD, "first", "1. Public issue."
        )
        cid = finding.data["comment"]
        args = [*self.check_args("status"), "--publish", "--finding", str(cid)]
        original = forge.posts[cid]["body"]
        forge.posts[cid]["body"] = "changed"
        self.command(args, 1)
        self.assertEqual(len(forge.posts), 1)
        forge.posts[cid]["body"] = original
        result = self.command(args)
        self.assertEqual(result["status"], "blocked")
        body = forge.posts[result["publication"]["comment"]]["body"]
        self.assertIn("BLOCKS", body)
        self.assertIn(f"#issuecomment-{cid}", body)
        self.assertNotIn("private-finding", body)

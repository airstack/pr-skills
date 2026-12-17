"""Installed merger pages, execution-bound coverage and landing protection."""

import hashlib
import json
import shlex
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.plugins.protocol import pages
from tests.integration.test_review_landing import HEAD, PublicationFixture


class Protocol(PublicationFixture):
    def setUp(self):
        super().setUp()
        self.claim()
        self.home = self.operator.store.directory.parent.parent
        path = ".agents/skills/pr-merger/SKILL.md"
        skill = self.home / path
        skill.parent.mkdir(parents=True)
        text = b"# Merger\nRead the policy."
        skill.write_bytes(text)
        sha = hashlib.sha1(
            f"blob {len(text)}\0".encode() + text, usedforsecurity=False
        ).hexdigest()
        config = self.home / ".aos-pr-skills/config"
        config.mkdir(parents=True)
        (config / "pr-skills.lock").write_text(f"tag v0.9.0\nfile {sha} {path}\n")
        (config / "config.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "roles": {
                        "merger": {"requiredReads": ["@builtin", "policy.md#Landing"]}
                    },
                }
            )
        )
        self.page = self.home / "policy.md"
        self.page.write_text("# Landing\nCheck CI\n# Other\nUnrelated")

    def test_queue_and_local_policy(self):
        root = self.operator.store.directory
        self.assertEqual(pages.load(root, "queue"), ())
        (self.home / ".aos-pr-skills/config/config.local.json").write_text(
            json.dumps({"roles": {"merger": {"requiredReads": ["policy.md#Local"]}}})
        )
        self.page.write_text("## Local ##\nRead this.\n## Other\n")
        self.assertEqual(
            pages.load(root, "merger")[-1].text, "## Local ##\nRead this.\n"
        )

    def invoke(self, *cmd, code=0):
        args = [
            "--repo-root",
            str(self.operator.store.directory.parent),
            "--as",
            "m",
            "e-m",
            *cmd,
        ]
        with (
            patch("aos.cli.lookup", return_value="node"),
            patch("aos.plugins.landing.commands.merge.GitHub", return_value=self.forge),
        ):
            reply = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
                cli, args, catch_exceptions=False
            )
        self.assertEqual(reply.exit_code, code, reply.output)
        return json.loads(reply.output)

    def test_recompute_required_reads_for_workflow_and_sdk(self):
        run = ["pr", "landing", "run", "--generation", "1", "--publish"]
        refused = self.invoke(*run, code=1)
        self.assertEqual(refused["code"], "protocol.required")
        self.assertEqual(refused["next"]["cmd"], "aos protocol files pr-merger")
        self.assertEqual(self.run_merge(True).code, "protocol.required")
        self.assertEqual(self.forge.put_count, 0)
        instructions = self.invoke("protocol", "files", "pr-merger")["data"]
        self.assertEqual(instructions["pages"][1]["text"], "# Landing\nCheck CI\n")
        command = shlex.split(instructions["command"])[1:]
        self.assertEqual(
            self.invoke(*command[:-2], code=1)["code"], "protocol.incomplete_coverage"
        )
        self.invoke(*command)
        self.invoke(*command)
        self.page.write_text("# Landing\nCheck CI and issue links.")
        self.assertEqual(self.invoke(*command, code=1)["code"], "protocol.stale_pages")
        self.assertEqual(self.run_merge(True).code, "protocol.required")
        self.assertEqual(self.forge.put_count, 0)
        updated = self.invoke("protocol", "files", "pr-merger")["data"]
        self.assertEqual(updated["generation"], 2)
        self.invoke(*shlex.split(updated["command"])[1:])
        self.assertEqual(self.invoke(*run)["code"], "merged_pending_reconciliation")
        self.assertEqual(self.forge.put_count, 1)

    def test_no_read_transaction_during_preparation_and_missing_page(self):
        def checked(*args):
            self.assertFalse(self.merger.state.db.in_transaction)
            return pages.load(*args)

        with patch("aos.plugins.protocol.load", side_effect=checked):
            self.assertEqual(
                self.merger.call("protocol.files", {"role": "owner"}).code,
                "protocol.role_mismatch",
            )
            fresh = self.merger.call("protocol.files", {"role": "merger"})
            self.assertEqual(fresh.exit_code, 0)
            self.page.unlink()
            self.assertEqual(
                self.merger.call(
                    "protocol.complete",
                    {"generation": 1, "digest": fresh.data["digest"]},
                ).code,
                "protocol.missing_page",
            )
            self.assertEqual(
                self.merger.call(
                    "landing.begin",
                    {"generation": 1, "pr": 7, "head": HEAD, "plan": self.plan},
                ).code,
                "protocol.missing_page",
            )

    def test_unbound_preview_and_changed_policy(self):
        import subprocess

        new_repo = self.home / "preview.git"
        subprocess.run(["git", "init", "--bare", "-q", new_repo], check=True)
        result = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
            cli,
            [
                "--repo-root",
                str(new_repo),
                "--operator",
                "protocol",
                "files",
                "pr-merger",
            ],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, 0, result.output)
        preview = json.loads(result.output)
        self.assertIsNone(preview["command"])
        self.assertFalse((new_repo / "aos/state.sqlite").exists())
        bound = self.invoke("protocol", "files", "pr-merger")["data"]
        self.assertNotEqual(preview["digest"], bound["digest"])
        self.invoke(*shlex.split(bound["command"])[1:])
        (self.home / ".aos-pr-skills/config/config.json").write_text(
            json.dumps(
                {"schema": 1, "roles": {"*": {"requiredReads": ["policy.md#Other"]}}}
            )
        )
        self.assertEqual(self.run_merge(True).code, "protocol.required")
        self.assertEqual(self.forge.put_count, 0)

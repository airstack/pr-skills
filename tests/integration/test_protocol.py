"""Installed merger pages, execution-bound coverage and landing protection."""

import hashlib
import json
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.plugins.protocol import pages
from tests.integration.test_review_landing import PublicationFixture


class Protocol(PublicationFixture):
    def setUp(self):
        super().setUp()
        self.claim()
        self.home = self.operator.store.directory.parent.parent
        config = self.home / ".aos/config"
        config.mkdir(parents=True)
        self.lock = config / "pr-skills.lock"
        lines = ["tag v0.9.0"]
        for name, body in (
            ("pr-reviewer/SKILL.md", "Reader skill"),
            ("pr-security-reviewer/SKILL.md", "Security skill"),
            ("pr-protocol/review/reviewer.md", "Read procedure"),
            ("pr-protocol/review/security.md", "Security procedure"),
            ("pr-merger/SKILL.md", "Never echo this skill."),
            ("pr-protocol/protocol.md", "Shared procedure"),
            ("pr-protocol/landing.md", "Landing"),
            ("pr-protocol/runtime/t3.md", "T3 details"),
        ):
            path = ".agents/skills/" + name
            skill = self.home / path
            skill.parent.mkdir(parents=True, exist_ok=True)
            text = body.encode()
            skill.write_bytes(text)
            sha = hashlib.sha1(
                f"blob {len(text)}\0".encode() + text, usedforsecurity=False
            ).hexdigest()
            lines.append(f"file {sha} {path}")
        self.lock.write_text("\n".join(lines) + "\n")
        (config / "config.jsonc").write_text(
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

    def test_specialized_reader_starts_and_resumes_without_new_authority(self):
        from aos.core.api import Caller
        from tests.integration.test_review_landing import connect

        directory = self.operator.store.directory
        with connect(directory, Caller("o", "e-o")) as owner:
            self.ok(
                owner,
                "seat.bind",
                seat="special",
                role="reviewer",
                identity="sec",
                execution="new",
                parent="o",
                route="t3:security",
                routing_verified=True,
                profile="security-reader",
                pr=7,
            )

        def start(role, *args, code=0):
            with patch.dict(
                "os.environ", T3CODE_THREAD_ID="security", AOS_SEAT="", AOS_EXECUTION=""
            ):
                result = CliRunner().invoke(
                    cli,
                    [
                        "--repo-root",
                        str(directory.parent),
                        "--raw-json",
                        "protocol",
                        role,
                        "--skill-version",
                        "0.9.0",
                        *args,
                    ],
                    catch_exceptions=False,
                )
            self.assertEqual(result.exit_code, code, result.output)
            return result.output

        self.assertIn("Role mismatch", start("pr-reviewer", code=1))
        security = "pr-security-reviewer"
        self.assertIn("Security procedure", start(security, "--operator"))
        self.assertNotIn("Security procedure", start("pr-reviewer", "--operator"))
        with connect(directory, Caller("special", "new")) as reviewer:
            self.assertEqual(reviewer.call("protocol.current", {}).data, {})
            self.assertEqual(
                reviewer.call("protocol.files", {"role": "reviewer"}).code,
                "protocol.role_mismatch",
            )
            for _ in range(2):
                data = json.loads(start(security))["data"]
                self.assertIn("Read procedure", str(data["pages"]))
                self.assertIn("Security procedure", str(data["pages"]))
                self.assertNotIn("Security skill", str(data["pages"]))
                self.assertNotIn("warning", data)
                self.assertEqual(
                    reviewer.call("protocol.current", {}).data["generation"], 1
                )

    def test_queue_warning_and_route_supplements(self):
        from types import SimpleNamespace

        from aos.core.api import Actor
        from aos.plugins.protocol import files
        from aos.plugins.protocol.commands import warning

        self.assertIn(
            "pr-coordinator/references/queue.md", warning("pr-queue", "1", "2")
        )
        prepared = pages.resolve(self.operator.store.directory, "merger")
        for route in ("t3:thread", "codex:session"):
            ctx = SimpleNamespace(
                actor=Actor(role="merger", seat="m", execution="e-m"),
                prepared=prepared,
                get={"seat/m": {"route": route, "role": "merger"}}.get,
            )

            result = files(ctx, SimpleNamespace(role="merger"))
            self.assertEqual(
                "T3 details" in str(result["pages"]), route.startswith("t3:")
            )

    def test_queue_and_local_policy(self):
        root = self.operator.store.directory
        self.assertEqual(pages.load(root, "queue")[0].text, "Shared procedure")
        (self.home / ".aos/config/config.local.jsonc").write_text(
            json.dumps({"roles": {"merger": {"requiredReads": ["policy.md#Local"]}}})
        )
        self.page.write_text("# Landing\nCheck CI\n## Local ##\nRead this.\n## Other\n")
        self.assertIn("Check CI", pages.load(root, "merger")[-2].text)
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
            patch.dict("os.environ", T3CODE_THREAD_ID=""),
            patch("aos.cli.lookup", return_value="node"),
            patch("aos.plugins.landing.commands.merge.GitHub", return_value=self.forge),
        ):
            reply = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
                cli, args, catch_exceptions=False
            )
        self.assertEqual(reply.exit_code, code, reply.output)
        self.stderr = reply.stderr
        return json.loads(reply.stdout)

    def test_automatic_record_and_change_warning(self):
        read = ["protocol", "pr-merger", "--skill-version"]
        fresh = self.invoke(*read, "0.9.0")["data"]
        self.assertNotIn("command", fresh)
        self.assertNotIn("Never echo", str(fresh))
        self.assertEqual(fresh["pages"][0]["text"], "Shared procedure")
        self.assertEqual(fresh["pages"][-1]["text"], "# Landing\nCheck CI\n")
        self.assertEqual(
            self.merger.call("protocol.current", {}).data["version"], "0.9.0"
        )
        self.lock.write_text(self.lock.read_text().replace("v0.9.0", "v0.9.1"))
        self.invoke("seat", "whoami")
        self.assertIn("Re-read .agents/skills/pr-merger/SKILL.md", self.stderr)
        stale = self.invoke(*read, "0.9.0")["data"]
        self.assertIn("0.9.1", stale["warning"])
        self.assertIn("primary checkout", stale["warning"])
        self.assertEqual(
            self.merger.call("protocol.current", {}).data["version"], "0.9.0"
        )
        self.invoke(*read, "0.9.1")
        self.assertEqual(
            self.merger.call("protocol.current", {}).data["version"], "0.9.1"
        )
        self.invoke("seat", "whoami")
        self.assertNotIn("Re-read", self.stderr)

    def test_inspection_and_dry_run_leave_no_record(self):
        self.invoke("protocol", "files", "pr-merger")
        self.invoke("--dry-run", "protocol", "pr-merger", "--skill-version", "0.9.0")
        self.assertEqual(self.merger.call("protocol.current", {}).data, {})

    def test_landing_does_not_require_a_protocol_receipt(self):
        run = ["pr", "landing", "run", "--generation", "1", "--publish"]
        self.assertEqual(self.invoke(*run)["code"], "merged_pending_reconciliation")
        self.assertEqual(self.forge.put_count, 1)

    def test_no_read_transaction_during_preparation_and_missing_page(self):
        def checked(*args):
            self.assertFalse(self.merger.state.db.in_transaction)
            return pages.resolve(*args)

        with patch("aos.plugins.protocol.resolve", side_effect=checked):
            self.assertEqual(
                self.merger.call("protocol.files", {"role": "owner"}).code,
                "protocol.role_mismatch",
            )
            fresh = self.merger.call("protocol.files", {"role": "merger"})
            self.assertEqual(fresh.exit_code, 0)
            self.page.unlink()
            self.assertEqual(
                self.merger.call("protocol.files", {"role": "merger"}).code,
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
        self.assertNotIn("command", preview)
        self.assertIn("T3 details", str(preview))
        self.assertFalse((new_repo / "aos/state.sqlite").exists())
        bound = self.invoke("protocol", "pr-merger", "--skill-version", "0.9.0")["data"]
        self.assertNotEqual(preview["digest"], bound["digest"])
        self.page.write_text("# Landing\nMore checks")
        changed = self.invoke("protocol", "pr-merger", "--skill-version", "0.9.0")[
            "data"
        ]
        self.assertEqual(changed["generation"], 2)

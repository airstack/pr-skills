"""Exercise the mounted Click commands in-process, including their help."""

import json
import unittest
from unittest.mock import patch

from click import Group
from click.testing import CliRunner

from aos.cli import cli
from tests.fixtures import SAMPLE


class CLI(unittest.TestCase):
    def test_watch_names_fleet_totals(self):
        from aos.core.output import render

        for route in ("watch", "watch.status", "watch.ack"):
            result = render(route, {"pending": {"seat": 4}, "delivery": None})
            self.assertIn("fleet_pending:", result)
            self.assertIn("delivery: none", result)

    def test_setup_formats_and_exit_codes(self):
        run = CliRunner(env={"AOS_RAW_JSON": None})
        args = ["--workspace", "absentforoutput", "setup", "check"]
        text = run.invoke(cli, args)
        self.assertEqual(text.exit_code, 1, text.output)
        self.assertTrue(text.stdout.startswith("Setup not ready"), text.output)
        self.assertIn("Problem: runtime.invalid_policy", text.stdout)
        for flag in ("--json", "--raw-json"):
            result = run.invoke(cli, [flag, *args])
            self.assertEqual(result.exit_code, text.exit_code)
            payload = json.loads(result.stdout)
            if flag == "--json":
                self.assertEqual(payload["route"], "setup.check")
                payload = payload["data"]
            self.assertFalse(payload["ready"])
        explain = run.invoke(cli, ["setup", "explain", "pr.landing.run"])
        self.assertIn("pr landing run  (write, preview)", explain.stdout)
        self.assertIn("children: pr.landing.merge", explain.stdout)

    def test_trace_and_preview_streams(self):
        run = CliRunner(env={"AOS_RAW_JSON": None})
        args = ["--dry-run", "fleet", "hold", "maintenance"]
        preview = run.invoke(cli, args)
        self.assertEqual(preview.exit_code, 0, preview.output)
        self.assertIn("Dry run", preview.stdout)
        self.assertIn("handler  skipped", preview.stderr)
        structured = run.invoke(cli, ["--json", *args])
        self.assertEqual(json.loads(structured.stdout)["execution"], "skipped")
        self.assertFalse(structured.stderr)
        traced = run.invoke(cli, ["--trace", "setup", "explain", "pr.landing.run"])
        self.assertIn("pr landing run", traced.stdout)
        self.assertIn("handler  execute", traced.stderr)

    def test_every_help_is_available_without_state(self):
        def paths(group, prefix=()):
            for name, command in group.commands.items():
                path = (*prefix, name)
                yield path
                if isinstance(command, Group):
                    yield from paths(command, path)

        with patch("aos.core.context.Store", side_effect=AssertionError):
            for path in paths(cli):
                with self.subTest(path=path):
                    result = CliRunner().invoke(cli, [*path, "--help"])
                    self.assertEqual(result.exit_code, 0, result.output)
                    self.assertIn("Example", result.output)
                    self.assertNotIn("aos pr pr ", result.output)
                    self.assertNotIn("aos --repo-root . ", result.output)
                    self.assertNotIn("aos --as ", result.output)

    def test_global_flags_at_any_depth(self):
        run = CliRunner(env={"AOS_RAW_JSON": None})
        for args in (
            ["--workspace", "test", "--dry-run", "--json", "fleet", "hold", "reason"],
            ["fleet", "--workspace=test", "--json", "hold", "reason", "--dry-run"],
            ["fleet", "hold", "reason", "--dry-run", "--as", "owner", "e1", "--json"],
        ):
            with (
                self.subTest(args=args),
                patch("aos.core.context.Store", side_effect=AssertionError),
            ):
                result = run.invoke(cli, args)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(json.loads(result.stdout)["execution"], "skipped")
        result = run.invoke(
            cli, ["fleet", "hold", "reason", "--as", "seat", "--dry-run"]
        )
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Missing value", result.output)

    def test_argument_boundaries(self):
        from aos.core.global_options import normalize

        forwarded = ["pr", "report", "--", "--as", "s", "e", "--json", "--dry-run"]
        self.assertEqual(normalize(cli, forwarded), forwarded)
        opts = ["setup", "report", "--title=--trace", "--body-file", "two words"]
        self.assertEqual(normalize(cli, [*opts, "--json"]), ["--json", *opts])

    def test_profile_pairs_calls_and_keeps_lock_samples_separate(self):
        result = CliRunner().invoke(
            cli, ["--raw-json", "inspect", "--profile", str(SAMPLE)]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        profile = json.loads(result.output)["profile"]
        self.assertEqual(profile["exits"], {"0": 3, "1": 1})
        self.assertEqual(profile["lock_samples_ns"]["fleet/fleet/hold_ns"]["n"], 2)
        self.assertEqual(profile["bytes_by_source"]["fleet"]["total"], 11484)
        self.assertNotIn("aaaaaaaaaaaaaaaa", result.output)

    def test_grouped_help_and_unbound_discovery(self):
        runner = CliRunner()
        with (
            patch("aos.routes.load", side_effect=AssertionError),
            patch("aos.core.context.Store", side_effect=AssertionError),
        ):
            for option in ("--help", "--help-all"):
                result = runner.invoke(cli, [option])
                self.assertEqual(result.exit_code, 0, result.output)
                for section in ("Work:", "Coordination:", "Operations:"):
                    self.assertIn(section, result.output)
                self.assertNotIn("  landing ", result.output)
                self.assertEqual("  api " in result.output, option == "--help-all")
        for path, expected in (
            ("pr", ["Inspect:", "Act:", "review", "publish", "landing", "report"]),
            ("pr landing", ["Queue:", "Grant and pull request:", "select", "merge"]),
            ("pr review attest", ["aos pr review attest"]),
            ("fleet hold", ["aos fleet hold"]),
            ("watch", ["--scope", "ack", "overdue"]),
        ):
            with self.subTest(path=path):
                result = runner.invoke(cli, [*path.split(), "--help"])
                self.assertEqual(result.exit_code, 0, result.output)
                for text in expected:
                    self.assertIn(text, result.output)

    def test_source_and_canonical_inventory_agree(self):
        from aos.routes import source_root

        routes = cli.commands
        paths = dict(routes.leaves())
        self.assertEqual(len(paths), len(list(routes.leaves())))
        for path, leaf in paths.items():
            with self.subTest(path=path):
                self.assertIsInstance(leaf.aos_write, bool)
                if path == "api.list":
                    continue
                source = leaf.aos_source.split(".")
                self.assertEqual(source_root(path.split(".")), source[0])
                cmd = cli
                for part in source:
                    cmd = cmd.commands[part]
                self.assertEqual(cmd.aos_path, path)
                self.assertEqual(cmd.aos_write, leaf.aos_write)

    def test_public_watch_forwards_overrides_and_preserves_explicit_zero(self):
        runner = CliRunner()
        with patch("aos.plugins.watch.commands._wait.arm") as arm:
            arm.return_value.immediate = {}
            result = runner.invoke(
                cli,
                [
                    "watch",
                    "--scope",
                    "pr/7",
                    "--timeout",
                    "0",
                    "--unified",
                    "--batch",
                    "1",
                    "--low-batch",
                    "2",
                    "--no-fallback",
                    "--fallback-after",
                    "5",
                ],
                catch_exceptions=False,
            )
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertEqual(arm.call_args.args[2:], ("pr/7", 0))
            self.assertEqual(arm.call_args.kwargs, {"unified": True, "explicit": True})
            result = runner.invoke(cli, ["watch", "--scope", "pr/7", "--no-unified"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertEqual(
                arm.call_args.kwargs, {"unified": False, "explicit": False}
            )
        self.assertIn("--unified", runner.invoke(cli, ["watch", "--help"]).output)
        self.assertEqual(
            runner.invoke(cli, ["watch", "--batch", "2", "status"]).exit_code, 2
        )

    def test_watch_supports_explicit_and_legacy_scope_without_eating_actions(self):
        runner = CliRunner()
        with patch("aos.plugins.watch.commands.watch.run") as wait:
            for args in ("watch pr/7 --timeout 0", "watch --scope pr/7 --timeout 0"):
                observed = runner.invoke(cli, args.split())
                self.assertEqual(observed.exit_code, 0, observed.output)
                self.assertEqual(wait.call_args.args[1:], ("pr/7", 0))
            for args in (
                "watch ack bad-token",
                "watch --scope pr/7 ack bad-token",
                "watch typo",
            ):
                observed = runner.invoke(cli, args.split())
                self.assertEqual(observed.exit_code, 2, observed.output)
            self.assertEqual(wait.call_count, 2)

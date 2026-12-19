"""No live consumer or GitHub access. Inspect the exact public payload."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.core.history import History
from aos.distribution.release import LOCK


class Reports(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q", self.root], check=True)
        lock = self.root / LOCK
        lock.parent.mkdir(parents=True)
        lock.write_text("tag v0.9.2\n")
        self.env = lock.with_name("config.jsonc")
        self.env.write_text(
            '{"managed": {"environment": {"AOS_SKILLS_UPSTREAM": "fork/project", "AOS_REPORT_PUBLIC_NAME": "airship", "AOS_HISTORY": "yes"}}}'
        )
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_HOST_FILE=str(self.root / "host"),
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        self.api = self.enterContext(patch("aos.plugins.board.github.GitHub.api"))
        self.runner = CliRunner()
        self.caller = ["--operator"]
        self.issue = {
            "number": 42,
            "html_url": "https://github.com/fork/project/issues/42",
        }

    def report(self, *options, dry=False, code=0):
        args = ["--repo-root", str(self.root), *self.caller, "--json"]
        if dry:
            args.append("--dry-run")
        r = self.runner.invoke(
            cli,
            [
                *args,
                "setup",
                "report",
                "--title",
                "Missed wake",
                "--body-file",
                "-",
                *options,
            ],
            input="My public description",
        )
        self.assertEqual(r.exit_code, code, (r.output, r.exception))
        return json.loads(r.stdout)

    def test_preview_search_and_offline(self):
        self.api.return_value = [
            {"number": 3, "title": "Missed wake"},
            {"number": 4, "title": "Missed wake", "pull_request": {}},
        ]
        data = self.report()["data"]
        self.assertEqual(
            data["possible_duplicates"], ["https://github.com/fork/project/issues/3"]
        )
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(len(self.api.call_args.args), 1)
        self.api.reset_mock()
        self.assertIn(
            "From airship operator on v0.9.2", str(self.report("--publish", dry=True))
        )
        self.api.assert_not_called()

    def test_bound_public_name_and_history(self):
        def run(*args):
            result = self.runner.invoke(cli, args)
            self.assertEqual(result.exit_code, 0, (result.output, result.exception))

        run("--operator", "machine", "enroll")
        prefix = ["--repo-root", str(self.root), "--operator"]
        with patch("aos.cli.lookup", return_value="R_123"):
            run(*prefix, "fleet", "init", "--repo", "private/secret")
        run(
            *prefix,
            "seat",
            "bind",
            "d",
            "--role",
            "director",
            "--identity",
            "private-id",
            "--execution",
            "private-exec",
            "--route",
            "t3:private",
            "--routing-verified",
        )
        self.caller = ["--as", "d", "private-exec"]
        self.api.side_effect = [
            self.issue,
            {"name": "v0.9.2"},
            {"name": "enhancement"},
            OSError(),
        ]
        result = self.report("--publish", "--kind", "enhancement")["data"]
        self.assertEqual(result["issue"], 42)
        self.assertEqual(result["unapplied_labels"], ["enhancement", "v0.9.2"])
        self.assertEqual(
            self.api.call_args_list[0].args,
            (
                "repos/fork/project/issues",
                {
                    "title": "Missed wake",
                    "body": "**pr-skills version:** v0.9.2\n\nMy public description\n\n– From airship pr-director on v0.9.2",
                },
            ),
        )
        self.assertEqual(
            self.api.call_args.args[1], {"labels": ["enhancement", "v0.9.2"]}
        )
        history = History(self.root / ".git/aos/events.sqlite").read()["events"]
        self.assertIn("upstream/fork/project/issues/42", str(history))
        self.assertNotIn("My public description", str(history))

    def test_no_public_name_or_usable_fleet(self):
        self.env.write_text("{}")
        self.caller = ["--as", "private-id", "private-exec"]
        self.api.return_value = []
        data = self.report()["data"]
        self.assertEqual(data["destination"], "airstack/pr-skills")
        self.assertIn("From unverified reporter on v0.9.2", data["body"])
        self.assertNotIn("private", data["body"])
        self.assertFalse((self.root / ".git/aos").exists())

    def test_manual_fallback_and_uncertain_post(self):
        self.env.write_text(
            '{"managed": {"environment": {"AOS_SKILLS_UPSTREAM": "/private/mirror"}}}'
        )
        self.assertIn("manually", str(self.report("--publish", code=1)))
        self.api.assert_not_called()
        self.env.write_text(
            '{"managed": {"environment": {"AOS_SKILLS_UPSTREAM": "git@github.com:fork/project.git"}}}'
        )
        self.api.side_effect = OSError()
        result = self.report("--publish", code=2)
        self.assertEqual(result["retry"], "after-reconcile")
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(self.api.call_args.args[0], "repos/fork/project/issues")

    def test_reject_oversize_before_stripping(self):
        result = self.runner.invoke(
            cli,
            [
                "--repo-root",
                str(self.root),
                "--operator",
                "setup",
                "report",
                "--title",
                "test",
                "--body-file",
                "-",
                "--publish",
            ],
            input="A" + " " * 65536 + "missing",
        )
        self.assertEqual(result.exit_code, 2, result.output)
        self.api.assert_not_called()

    def test_missing_kind_label_still_applies_version(self):
        self.api.side_effect = [
            self.issue,
            {"name": "v0.9.2"},
            OSError(),
            [{"name": "v0.9.2"}],
        ]
        result = self.report("--publish")["data"]
        self.assertEqual(result["unapplied_labels"], ["bug"])
        self.assertEqual(self.api.call_args.args[1], {"labels": ["v0.9.2"]})

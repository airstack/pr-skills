"""Both helpers work with local inputs and no bound seat, network or authority."""

import json
import os
import subprocess
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory

from click.testing import CliRunner

from aos.plugins.project.commands import pr


class Resolution(unittest.TestCase):
    def git(self, *args):
        return (
            subprocess.check_output(
                ["git", "-c", "core.hooksPath=/dev/null", *args],
                env={
                    **os.environ,
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                },
            )
            .decode()
            .strip()
        )

    def test_replay_of_a_conflict_and_extra_hand_edit(self):
        runner = CliRunner(env={"AOS_RAW_JSON": "1"})
        with TemporaryDirectory() as directory, chdir(directory):
            self.git("init", "-q", "-b", "main")
            self.git("config", "user.name", "fixture")
            self.git("config", "user.email", "test@example.invalid")
            name = "á * row.txt"
            table = Path(name)
            extra = Path("other")
            table.write_text("start\n")
            extra.write_text("base\n")
            self.git("add", ".")
            self.git("commit", "-qm", "base")
            self.git("checkout", "-qb", "feature")
            table.write_text("start\npr\n")
            self.git("commit", "-qam", "pr")
            self.git("checkout", "-q", "main")
            table.write_text("start\nmain\n")
            extra.write_text("main\n")
            self.git("commit", "-qam", "main")

            def check(*args, code=0):
                result = runner.invoke(pr, ["resolution", *args, "--base", "main"])
                self.assertEqual(
                    result.exit_code, code, result.output or result.exception
                )
                return json.loads(result.output)

            self.assertEqual(check("--scope", "feature")["conflicts"], [name])
            self.assertEqual(check("feature", "main", code=1)["result"], "STOP")

            def merge():
                self.git("add", ".")
                return self.git(
                    "commit-tree",
                    self.git("write-tree"),
                    "-p",
                    "feature",
                    "-p",
                    "main",
                    "-m",
                    "resolve",
                )

            table.write_text("start\nmain\npr\n")
            self.assertEqual(check("feature", merge())["result"], "CLEAN")
            table.write_text("start\npr\n")
            extra.write_text("base\n")
            resolved = merge()
            before = self.git("status", "--porcelain")
            decision = check("feature", resolved)
            self.assertEqual(decision["result"], "READ")
            self.assertEqual(set(decision["read"]), {name, "other"})
            self.assertEqual(decision["extra"], ["other"])
            self.assertEqual(self.git("status", "--porcelain"), before)
            check("feature", resolved, "--out", "read.diff")
            report = Path("read.diff").read_text()
            self.assertIn("## reviewed", report)
            self.assertIn("## resolved", report)
            self.assertEqual(
                runner.invoke(pr, ["resolution", "--scope", "feature"]).exit_code, 2
            )


class KnownRed(unittest.TestCase):
    def test_complete_trace_required_per_shard(self):
        log = """[py] F
[web] RUN v4.2.0 /repo/web
[web] Failed Tests 1
[web] FAIL src/case.ts > suite > miscounts
[py] FAILED tests/demo.py::Case::test_foo - AssertionError: wrong count 1
[web] AssertionError: wrong count 2
[web] Tests 1 failed
[py] 1 failed in 0.2s
GATE-PARTS|py,web
GATE-PART|py|fail
GATE-PART|web|fail
"""
        args = [
            "known-red",
            "--log",
            "-",
            "--entry",
            "tests/demo.py::Case::test_foo::wrong count 1",
            "--entry",
            "web/src/case.ts::suite > miscounts::wrong count 2",
        ]
        runner = CliRunner(env={"AOS_RAW_JSON": "1"})
        result = runner.invoke(pr, args, input=log)
        self.assertEqual(result.exit_code, 0, result.output or result.exception)
        self.assertEqual(json.loads(result.output)["matched"], [1, 2])
        for damaged in (
            log.replace("wrong count 2", "unexpected message"),
            log.replace("Tests 1 failed", "Tests 2 failed"),
            log.replace("GATE-PART|web|fail", ""),
            log.replace("GATE-PARTS|py,web", "GATE-PARTS|py,web,late"),
            log.replace("GATE-PART|py|fail", "GATE-PART|py|pass"),
        ):
            probe = runner.invoke(pr, args, input=damaged)
            self.assertEqual(probe.exit_code, 1, probe.output)
            self.assertNotIn("unexpected message", probe.output)
        self.assertEqual(
            runner.invoke(pr, [*args, "--entry", "bad"], input=log).exit_code, 2
        )

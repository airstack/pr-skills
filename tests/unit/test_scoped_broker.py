import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import click
from click.testing import CliRunner

from aos.forge.transport import ForgeError
from aos.plugins.scoped import broker
from aos.plugins.scoped.runtime import compose

HEAD = "a13be420123456789abcdef0123456789abcdef0"
TREE = "b" * 40


def run(**kw):
    row = {
        "id": "tb-1",
        "repo": "Example/App",
        "head": HEAD,
        "tree": TREE,
        "suite": "unit",
        "shape": "whole",
        "where": "remote",
        "startedAt": "2026-12-17T18:30:00.100Z",
        "endedAt": "2026-12-17T18:31:00.200Z",
        "exitCode": 0,
        "endedHow": "done",
        "shards": [{"log": {"tests": {"passed": 10, "failed": 1, "skipped": 2}}}],
    }
    row.update(kw)
    return row


class Evidence:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def publish(self, api, pr, provider, records):
        self.calls.append((api, pr, provider, records))
        if self.error:
            raise self.error
        return {"state": "observed"}


class Broker(unittest.TestCase):
    def setUp(self):
        self.pr = SimpleNamespace(number=203, head=HEAD)
        self.api = SimpleNamespace(
            repository=SimpleNamespace(name="example/app"), pull=lambda n: self.pr
        )
        self.evidence = Evidence()
        self.runs = [run()]
        self.tree = TREE
        self.calls = []
        for target, value in {
            "_checkout": mock.Mock(return_value=Path("/consumer")),
            "_forge": mock.Mock(return_value=self.api),
            "_evidence": mock.Mock(side_effect=lambda: self.evidence),
            "_usage": mock.Mock(side_effect=self.usage),
            "_git": mock.Mock(side_effect=lambda root, *args: self.tree),
        }.items():
            patcher = mock.patch.object(broker, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def usage(self, root, repo, days):
        self.calls.append((root, repo, days))
        return self.runs

    def invoke(self, *args):
        cmd = compose(Path("/consumer"), broker.ACTIONS, loader=lambda *_: None)
        return CliRunner().invoke(cmd, [*args, "--json"])

    def test_publishes_verified_run_with_counts(self):
        result = self.invoke(
            "test-broker",
            "publish",
            "203",
            "--skill",
            "pr-implementer",
            "--agent",
            "builder",
        )
        self.assertEqual(result.exit_code, 0, result.output)
        ((_, pr, provider, records),) = self.evidence.calls
        self.assertEqual((pr, provider), (self.pr, "test-broker"))
        self.assertEqual(
            records,
            [
                {
                    "head": HEAD,
                    "suite": "unit",
                    "run": "tb-1",
                    "attempt": 1,
                    "started": "2026-12-17T18:30:00.100Z",
                    "completed": "2026-12-17T18:31:00.200Z",
                    "result": "passed",
                    "environment": "remote",
                    "inputs": f"tree:{TREE}",
                    "total": 13,
                    "passed": 10,
                    "failed": 1,
                    "skipped": 2,
                    "skill": "pr-implementer",
                    "agent": "builder",
                }
            ],
        )
        self.assertEqual(self.calls, [(Path("/consumer"), "example/app", 7)])
        out = json.loads(result.stdout)["data"]
        self.assertEqual(
            out["summary"], ["#203 · unit · passed · reported on a13be42 · run tb-1"]
        )
        self.assertEqual(out["published"], records)

    def test_failed_exit_and_omitted_counts(self):
        self.runs = [run(exitCode=1, shards=[], where="local")]
        self.invoke("test-broker", "publish", "203")
        row = self.evidence.calls[0][3][0]
        self.assertEqual(row["result"], "failed")
        self.assertFalse({"total", "passed", "failed", "skipped"} & row.keys())
        self.assertNotIn("skill", row)

    def test_partial_log_counts_are_omitted(self):
        self.runs = [
            run(
                shards=[
                    {"log": {"tests": {"passed": 1, "failed": 0, "skipped": 0}}},
                    {"log": None},
                ]
            )
        ]
        self.invoke("test-broker", "publish", "203")
        self.assertNotIn("total", self.evidence.calls[0][3][0])

    def test_never_relabels_other_heads_or_dirty_runs(self):
        self.runs = [
            run(id="old", head="c" * 40),
            run(id="dirty", tree="d" * 40),
            run(id="foreign", repo="other/app"),
            run(id="narrow", shape="narrowed"),
            run(id="busy", endedHow="not started", exitCode=3),
            run(id="signal", exitCode=143),
            run(id="infra", exitCode=3),
            run(id="open", endedAt=None),
        ]
        result = self.invoke("test-broker", "publish", "203")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.evidence.calls, [])
        out = json.loads(result.stdout)["data"]
        reasons = {s["run"]: s["reason"] for s in out["skipped"]}
        self.assertEqual(
            sorted(reasons),
            ["busy", "dirty", "infra", "narrow", "open", "signal"],
        )
        self.assertIn("dirty or unverified", reasons["dirty"])
        self.assertEqual(out["published"], [])
        self.assertIn("No verified completed", out["warnings"][0])

    def test_head_missing_from_checkout_verifies_nothing(self):
        self.tree = None
        out = json.loads(self.invoke("test-broker", "publish", "203").stdout)["data"]
        self.assertEqual(self.evidence.calls, [])
        self.assertEqual(out["skipped"][0]["reason"], "head not in checkout")

    def test_keeps_newest_runs_per_suite_and_filters(self):
        self.runs = [
            run(
                id=f"u{i}",
                startedAt=f"2026-12-17T18:3{i}:00Z",
                endedAt=f"2026-12-17T18:4{i}:00Z",
            )
            for i in range(5)
        ] + [run(id="l1", suite="lint")]
        self.invoke(
            "test-broker", "publish", "203", "--suite", "unit", "--suite", "e2e"
        )
        rows = self.evidence.calls[0][3]
        self.assertEqual([r["run"] for r in rows], ["u2", "u3", "u4"])
        out = json.loads(
            self.invoke("test-broker", "publish", "203", "--suite", "e2e").stdout
        )["data"]
        self.assertEqual(out["missing"][0]["suite"], "e2e")

    def test_unconfirmed_write_names_exact_retry(self):
        self.evidence.error = ForgeError("reply lost")
        result = self.invoke("test-broker", "publish", "203")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("reply lost", result.output)
        self.assertIn("Retry with aos test-broker publish 203", result.output)

    def test_backfill_publishes_without_raising(self):
        out = broker.backfill(self.api, self.pr)
        self.assertEqual(
            out["summary"], ["#203 · unit · passed · reported on a13be42 · run tb-1"]
        )
        self.assertEqual(len(self.evidence.calls), 1)

    def test_backfill_reports_gaps_instead_of_interrupting(self):
        self.evidence.error = ForgeError("rate limit")
        out = broker.backfill(self.api, self.pr)
        self.assertEqual(out["published"], [])
        self.assertEqual(out["next"], "aos test-broker publish 203")
        self.assertIn("rate limit", out["warnings"][0])
        broker._usage.side_effect = click.ClickException(
            "test-broker is not on the PATH."
        )
        out = broker.backfill(self.api, self.pr)
        self.assertIn("not on the PATH", out["warnings"][0])
        self.assertEqual(out["next"], "aos test-broker publish 203")

    def test_missing_run_names_publish_after_completion(self):
        self.runs = []
        out = broker.backfill(self.api, self.pr)
        self.assertIn(
            "After it completes, run aos test-broker publish 203", out["next"]
        )
        self.assertNotIn("scripts/test.sh", out["next"])
        self.assertEqual(self.evidence.calls, [])

    def test_bad_head_is_refused(self):
        self.pr.head = "abc"
        self.assertNotEqual(self.invoke("test-broker", "publish", "203").exit_code, 0)
        self.assertEqual(broker.backfill(self.api, self.pr)["published"], [])

    def test_exports_one_write_action(self):
        (cmd,) = broker.ACTIONS
        self.assertEqual(cmd.aos_path, "test-broker.publish")
        self.assertTrue(cmd.aos_write)


class Usage(unittest.TestCase):
    """The broker call itself. Patches the process boundary only."""

    def call(self, stdout, code=0, which="/bin/test-broker"):
        done = subprocess.CompletedProcess([], code, stdout, "")
        with (
            mock.patch.object(broker.shutil, "which", return_value=which),
            mock.patch.object(broker.subprocess, "run", return_value=done) as proc,
        ):
            try:
                return broker._usage(Path("/consumer"), "example/app", 3), proc
            except click.ClickException as exc:
                return exc, proc

    def test_reads_history_without_running_tests(self):
        runs, proc = self.call(json.dumps({"schema": broker.SCHEMA, "runs": [run()]}))
        self.assertEqual(runs, [run()])
        argv = proc.call_args.args[0]
        self.assertEqual(argv[:3], ["test-broker", "usage", "--runs"])
        self.assertNotIn("run", argv[1:2])
        self.assertEqual(argv[argv.index("--repo") + 1], "example/app")
        self.assertEqual(proc.call_args.kwargs["cwd"], Path("/consumer"))

    def test_rejects_unusable_answers(self):
        for stdout, code, which in [
            ("{}", 0, "/bin/test-broker"),
            ("not json", 0, "/bin/test-broker"),
            (
                json.dumps({"schema": "test-broker-usage/3", "runs": []}),
                0,
                "/bin/test-broker",
            ),
            (json.dumps({"schema": broker.SCHEMA}), 0, "/bin/test-broker"),
            (json.dumps({"schema": broker.SCHEMA, "runs": []}), 2, "/bin/test-broker"),
            ("", 0, None),
        ]:
            with self.subTest(stdout=stdout, code=code, which=which):
                result, _ = self.call(stdout, code, which)
                self.assertIsInstance(result, click.ClickException)


if __name__ == "__main__":
    unittest.main()

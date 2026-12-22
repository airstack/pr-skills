import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aos.plugins.test_broker import Failure, history, select

HEAD, TREE = "a"*40, "b"*40
RUN = dict(repo="Acme/App", head=HEAD, tree=TREE, suite="unit", id="L1",
           endedHow="done", shape="whole", exitCode=0, where="remote",
           startedAt="2026-01-01T01:00:00+01:00", endedAt="2026-01-01T00:01:00Z")


def choose(*rows, **kw):
    return select(rows, "acme/app", HEAD, TREE, **kw)


class Selection(unittest.TestCase):
    def test_rules(self):
        for reason, changes in [
            ("malformed", dict(id="a b", tree=None)),
            ("no tree recorded", dict(tree=None, shape="part")),
            ("tree differs from the head (dirty or other snapshot)", dict(tree=HEAD)),
            ("infrastructure failure", dict(endedHow="infra", exitCode=3)),
            ("did not complete (done)", dict(endedAt=None)),
            ("did not complete (running)", dict(endedHow=None)),
            ("infrastructure failure", dict(endedHow="error")),
            ("exit null is not a test result", dict(exitCode=None)),
            ("malformed", dict(where=None)),
            ("did not complete (future)", dict(endedHow="future")),
            *((v, dict(endedHow=v)) for v in ("released", "not started", "advised")),
            ("narrowed run", dict(argsN=2)), ("narrowed run", dict(shape="part")),
            *((f"exit {n} is not a test result", dict(exitCode=n)) for n in (3,137,-1)),
            ("no valid times", dict(endedAt="2020-01-01T00:01:00Z")),
            ("no valid times", dict(endedAt="2026-01-01T00:01:00")),
        ]:
            result = choose(RUN | changes)
            self.assertEqual(result["skipped"][0]["reason"], reason)
            self.assertFalse(result["records"])
        self.assertEqual(choose(None)["skipped"], [dict(reason="malformed")])

    def test_selection(self):
        rows = [RUN | dict(id=str(i), exitCode=i) for i in range(5)]
        result = choose(*rows, RUN | dict(suite="lint"), RUN | dict(head=TREE),
                        RUN | dict(repo="other"), suites=["unit","missing"])
        self.assertEqual(choose(RUN | dict(suite=[]), suites={"unit"})["records"], [])
        self.assertEqual(result["other_heads"], 1)
        self.assertEqual(result["missing"], ["missing"])
        self.assertEqual([r["run"] for r in result["records"]], ["4","2","1"])
        self.assertEqual(result["records"][0]["result"], "failed")
        self.assertFalse(select([RUN | dict(head="a"*64)], "acme/app","a"*64,TREE)["records"])
        with self.assertRaises(Failure):
            choose(*(RUN | dict(suite=str(i)) for i in range(25)))

    def test_counts_privacy(self):
        shard = dict(log=dict(tests=dict(passed=2,failed=0,skipped=1)),host="SECRET")
        row = RUN | dict.fromkeys(("machine","account","worktree","whereMessage"),"SECRET")
        result = choose(row | dict(shards=[shard]*2), row | dict(tree=None))
        self.assertNotIn("SECRET", str(result))
        record = result["records"][0]
        self.assertEqual(record["total"], 6)
        self.assertEqual(record["started"], "2026-01-01T00:00:00.000Z")
        for shards in ([], [shard,{}], [dict(log=dict(tests=dict(passed=True,failed=0,skipped=1)))]):
            self.assertNotIn("total", choose(row | dict(shards=shards))["records"][0])

    def test_usage(self):
        with tempfile.TemporaryDirectory() as d, patch.dict("os.environ", PATH=d):
            binary = Path(d,"test-broker")
            with self.assertRaises(Failure) as caught:
                history("a/b")
            self.assertEqual(caught.exception.details["message"], "test-broker is not on the PATH")
            binary.write_text(f'#!/bin/sh\necho "$@" > {d}/args\n[ "$1" = usage ] || exit 9\necho \'{{"schema":"test-broker-usage/2","runs":[]}}\'\n')
            binary.chmod(0o700)
            self.assertEqual(history("a/b"), [])
            self.assertEqual(Path(d,"args").read_text().strip(), "usage --runs --json --no-color --days 7 --repo a/b")

    @patch("subprocess.run")
    def test_schema_timeout(self, run):
        run.return_value.returncode = 0
        for minor in ("2","2.1"):
            run.return_value.stdout = json.dumps(dict(schema="test-broker-usage/"+minor,runs=[RUN]))
            self.assertEqual(history("a/b")[0], RUN)
            self.assertEqual(run.call_args.kwargs["timeout"], 30)
        for data, reason in [
            ([], "expected an object"),
            ({}, "answered schema missing"),
            (dict(schema="test-broker-usage/2"), "expected a runs list"),
            *((dict(schema="test-broker-usage/"+v, runs=[]),
               "answered schema test-broker-usage/"+v) for v in ("1","20","3")),
        ]:
            if isinstance(data, dict):
                data.update(machine="SECRET", providers=[dict(account="SECRET")])
            run.return_value.stdout = json.dumps(data)
            with self.assertRaises(Failure) as caught:
                history("a/b")
            self.assertIn(reason, caught.exception.details["message"])
            self.assertNotIn("SECRET", str(caught.exception.details))
        run.return_value.stdout = "not JSON SECRET"
        run.return_value.stderr = "SECRET"
        for code, reason in ((0, "invalid JSON"), (1, "usage failed (1)")):
            run.return_value.returncode = code
            with self.assertRaises(Failure) as caught:
                history("a/b")
            self.assertIn(reason, caught.exception.details["message"])
            self.assertNotIn("SECRET", str(caught.exception.details))
        run.side_effect = subprocess.TimeoutExpired("usage", 10)
        with self.assertRaises(Failure):
            history("a/b", backfill=True)
        self.assertEqual(run.call_args.kwargs["timeout"], 10)

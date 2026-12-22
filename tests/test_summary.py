import json
import os

from pathlib import Path
from unittest.mock import patch

from aos.observe import reader, summary
from tests.test_logging import LoggingCase


class Summary(LoggingCase):
    def setUp(self):
        super().setUp()
        self.file = self.root / "logs/commands-1.jsonl"
        self.file.parent.mkdir(exist_ok=True)
        self.base = dict(kind="command", command="report", mode="read", call="a", time=4000,
                         elapsed_ms=10, exit=0, code="OK", role="owner", seat="@owner-1")

    def write(self, *rows):
        self.file.write_text("".join(json.dumps(self.base | row, separators=(",", ":")) + "\n" for row in rows))

    def report(self, **kwargs):
        return summary.summarize(self.host.store, self.layers, True, since=0, until=10800, **kwargs)

    def test_help_sessions(self):
        self.write(*(dict(flags=[flag], session=s, mode="write", seat=None, role=None)
                     for flag, s in [("-h", "a"), ("--help", "a"), ("--help", "b"), ("--help", None)]))
        report = self.report()
        self.assertEqual(report["total"]["help_calls"], 4)
        self.assertEqual(report["help"], [dict(command="report", calls=4, sessions=2)])
        self.assertIn("report  4 calls  2 sessions", summary.render(report))
        self.assertEqual(report["groups"][0]["commands"][0]["mode"], "read")

    def test_percentiles(self):
        for n, median, p95 in ((1, 1, 1), (2, 1, 2), (20, 10, 19), (21, 11, 20)):
            self.write(*(dict(elapsed_ms=i, exit=2 if i == 1 else 0, code="USAGE" if i == 1 else "OK")
                         for i in range(1, n+1)))
            command, = self.report()["groups"][0]["commands"]
            self.assertEqual([command[k] for k in ("n", "p50_ms", "p95_ms", "max_ms")], [n, median, p95, n])
            self.assertEqual((command["refused"], command["outcomes"]["USAGE"]), (1, 1))

    def test_grouping(self):
        self.db.execute("INSERT INTO topics(id,address) VALUES('pr:1','pr:1')")
        self.db.execute("INSERT INTO topic_links VALUES('pr:1','main','x')")
        self.write(dict(topics=["pr:1", "pr:2"], work=["issue:3"]))
        for by, expected in (("pr", ["pr:1", "pr:2"]), ("issue", ["issue:3"]), ("seat", ["@owner-1"]),
                             ("role", ["owner"]), ("command", ["report"]), ("lane", ["main/x"]),
                             ("day", ["1970-01-01"]), ("hour", ["1970-01-01T01", "1970-01-01T02"])):
            result = self.report(by=by)
            self.assertEqual([g["key"] for g in result["groups"]], expected)
            self.assertEqual(result["total"]["multi"], int(by == "pr"))
        self.assertEqual(result["groups"][1]["count"], 0)
        self.assertEqual(self.report(topic="issue:3")["total"]["count"], 1)

    def test_gaps(self):
        self.write(dict(kind="command.start", mode="wait"), dict(mode="wait"),
                   dict(kind="command.start", mode="wait", call="b"))
        gap = self.file.parent / "gap"
        gap.touch()
        os.utime(gap, (3900, 3900))
        (self.root / "events/losses").write_text("1 quota\n2 log_write 4000\n3 log_write 10800\n4 quota 5000\n")
        result = self.report()
        self.assertEqual(result["total"]["unfinished"], 1)
        self.assertTrue(result["window"]["clipped"])
        self.assertEqual(result["window"]["covered_from"], 3900)
        self.assertEqual(result["coverage"]["losses"], {"log_write": 2})
        self.assertEqual(result["coverage"]["history"]["losses"], {"quota": 4})
        self.assertEqual(result["coverage"]["losses_untimed"], 1)
        self.assertEqual(reader.status(self.host.store)["losses"]["log_write"], 5)

    def test_fold(self):
        self.write(*(dict(seat=str(i), elapsed_ms=i) for i in range(102)))
        groups = self.report(by="seat")["groups"]
        self.assertEqual(len(groups), 100)
        self.assertEqual((groups[-1]["key"], groups[-1]["count"]), ("other", 3))
        self.assertEqual(sum(g["count"] for g in groups), 102)

    def test_cap(self):
        self.write({})
        with self.file.open("ab") as stream:
            stream.write(b'{"kind":"wait.arm"}\n' * 399998 + b'bad\n')
        future = self.file.with_name("commands-3.jsonl")
        future.touch()
        old = self.file.with_name("commands--4.jsonl")
        old.touch()
        opened = []
        original = Path.open
        def track(path, *args, **kwargs):
            opened.append(path)
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", track):
            info = self.report()["coverage"]
        self.assertNotIn(future, opened)
        self.assertNotIn(old, opened)
        self.assertTrue(info["truncated"])
        self.assertAlmostEqual(info["oldest_scanned"], 3999.99)
        self.assertEqual(info["scanned"]["rows"], 300000)

    def test_cli(self):
        for noun in ("summary", "log", "read"):
            self.cli("events", noun, "--since", "2d")
        self.cli("events", "summary", "--by", "role", "--since", "6h", "--until", "30m")
        result = self.cli("events", "summary", "--since", "30m", "--until", "2d", status=2)
        self.assertEqual(result["code"], "USAGE")

    def test_current_membership_and_clipping(self):
        self.db.execute("INSERT INTO seats(id,alias) VALUES('a','@owner-1')")
        self.db.execute("INSERT INTO memberships VALUES('a','main','x')")
        self.write({})
        result = self.report(by="lane")
        self.assertEqual(result["groups"][0]["key"], "main/x")
        self.assertEqual(result["window"]["covered_from"], 3600)
        text = summary.render(result)
        self.assertIn("current lanes", text)
        self.assertIn("p95 ms", text)
        self.assertNotIn("{", text)

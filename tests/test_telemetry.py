import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from aos.host import config
from aos.integrations.telemetry.export import history, commands
from aos.observe.store import SCHEMA


class RoleReadingFixtures(unittest.TestCase):
    def test_coverage_windows(self):
        from aos.integrations.telemetry.export import read_fields

        cases = json.loads((Path(__file__).parent / "fixtures/role-reading.json").read_text())
        self.assertEqual([case["expected"] for case in cases], [
            "covered", "partial", "unread", "unread", "unknown", "covered_native", "unknown", "unread",
        ])
        for case in cases:
            for row in case["commands"]:
                key = "expect" if row["command"] == "seat start" else "reads"
                self.assertEqual(read_fields(row), {key: row[key]})


class Telemetry(unittest.TestCase):
    def test_runtime(self):
        self.assertFalse(config.RUNTIME["telemetry"]["enabled"])
        for options in ({"enabled": 1}, {"tag": "two words"}, {"extra": "no"}):
            with self.assertRaises(ValueError):
                config.validate("runtime", {"telemetry": options})

    def fixture(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "events").mkdir()
        path = root / "events/events.sqlite"
        db = self.enterContext(closing(sqlite3.connect(path)))
        db.executescript(SCHEMA + "INSERT INTO store VALUES('gen',0,0);")
        self.enterContext(patch("aos.integrations.telemetry.export.open_history",
                                side_effect=lambda _: closing(sqlite3.connect(path))))
        return root, db

    def test_stable_boundary(self):
        root, db = self.fixture()

        def add(start, stop):
            for seq in range(start, stop):
                event = dict(id=str(seq), seq=seq, type="mail", call="call", topic="issue:17",
                             seat_id=None, execution=None, recorded_at=1, v=1)
                db.execute("INSERT INTO events(seq,payload) VALUES(?,?)", (seq, json.dumps(event)))
            db.commit()

        def read(cursor):
            result = dict(high=2050)
            with redirect_stdout(io.StringIO()) as out:
                history(root, cursor, result)
            pages = [json.loads(line)["history"] for line in out.getvalue().splitlines()[1:]]
            self.assertTrue(all(len(page) <= 128 for page in pages))
            return result, [row["seq"] for page in pages for row in page]

        add(1, 2050)
        cursor, rows = read({})
        self.assertEqual(rows, list(range(1, 2049)))
        self.assertTrue(cursor["behind"])
        add(2050, 2051)
        cursor, rows = read(cursor)
        self.assertEqual(rows, [2049])
        self.assertTrue(cursor["behind"])
        cursor, rows = read(cursor)
        self.assertEqual(rows, [2050])
        self.assertFalse(cursor["behind"])

    def test_delayed(self):
        root, db = self.fixture()
        cursor = {}
        for seq in (2, 1):
            event = dict(id=str(seq), seq=seq, type="mail", call="call", topic="pr:17",
                         seat_id=None, execution=None, recorded_at=1, v=1, data={"body": "private"})
            db.execute("INSERT INTO events(seq,payload) VALUES(?,?)", (seq, json.dumps(event)))
            db.commit()
            result = dict(high=2)
            with redirect_stdout(io.StringIO()) as out:
                history(root, cursor, result)
            self.assertNotIn("private", out.getvalue())
            self.assertEqual(json.loads(out.getvalue().splitlines()[1])["history"][0]["seq"], seq)
            self.assertEqual(result["gaps"], seq - 1)
            cursor = result

    def test_malformed_logs(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "logs").mkdir(mode=0o700)
        path = root / "logs/commands-1.jsonl"
        good = dict(kind="command", command="config", time=2, elapsed_ms=1,
                    phases_ms=dict(startup=0, lock=0, handler=1, commit=0, output=0))
        rows = [dict(good, phases_ms={}), dict(good, time=None), good]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        path.chmod(0o600)
        result = dict(malformed=0, latest_us=0)
        with redirect_stdout(io.StringIO()) as out:
            commands(root, {}, result)
        self.assertEqual(result["malformed"], 2)
        self.assertEqual(len(json.loads(out.getvalue())["commands"]), 1)

    def test_log_boundary(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "logs").mkdir(mode=0o700)
        path = root / "logs/commands-1.jsonl"
        path.write_text('{"kind":"trace","body":"private"}\n{"kind":"trace"')
        path.chmod(0o600)
        result = dict(losses=0)
        commands(root, {}, result)
        self.assertTrue(result["behind"])
        self.assertEqual(next(iter(result["logs"].values())), path.read_bytes().index(b"\n")+1)

    def test_workflow_action(self):
        root, db = self.fixture()
        head = "a" * 40
        for seq, (name, fields) in enumerate((
            ("pr approve", dict(head=head)), ("pr ready", dict(head="private")), ("private", dict(head=head)),
            ("pr tests publish", dict(head=head, state="success", context="private")),
            ("pr tests publish", dict(head=head, state=["private"])),
            ("pr merge", dict(head=head, merged_at=5, train="pr:8")),
            ("pr merge", dict(head=head, observed=True, merged_at=5.0, train="pr:org/project#8")),
            ("pr merge", dict(head=head, observed=True, merged_at="private", train="private")),
        ), 1):
            event = dict(id=str(seq), seq=seq, type="workflow.recorded", topic="pr:7", call="test",
                         seat_id=None, execution=None, recorded_at=1, v=1,
                         data={"kind_name": name, "message": "private", "path": "/private"} | fields)
            db.execute("INSERT INTO events(seq,payload) VALUES(?,?)", (seq, json.dumps(event)))
        db.commit()
        with redirect_stdout(io.StringIO()) as out:
            history(root, {}, dict(high=8))
        self.assertNotIn("private", out.getvalue())
        rows = json.loads(out.getvalue().splitlines()[1])["history"]
        self.assertEqual([(r.get("action"), r.get("head"), r.get("state")) for r in rows], [
            ("approve", head, None), ("ready", None, None), (None, None, None),
            ("tests-publish", head, "success"), ("tests-publish", head, None),
            *[("merge", head, None)]*3,
        ])
        self.assertEqual([{k: r[k] for k in ("observed", "merged_at", "train") if k in r} for r in rows[5:]],
                         [{}, dict(observed=True, merged_at=5.0, train="pr:org/project#8"), dict(observed=True)])

    def test_start_checkpoint(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "logs").mkdir(mode=0o700)
        path = root / "logs/commands-1.jsonl"
        start = dict(kind="command.start", call="c"*32, command="inbox --wait", mode="wait",
                     time=1, elapsed_ms=1, session_from="seat")
        path.write_text(json.dumps(start) + "\n")
        path.chmod(0o600)
        first = dict(malformed=0, latest_us=0)
        with redirect_stdout(io.StringIO()) as out:
            commands(root, {}, first)
        self.assertEqual(json.loads(out.getvalue()), {"commands": [start]})
        with path.open("a") as stream:
            print(json.dumps(start | dict(kind="wait.arm")), file=stream)
            print(json.dumps(start | dict(kind="command", time=2, exit=0, code="OK",
                  phases_ms=dict(startup=0, lock=0, handler=1, commit=0, output=0))), file=stream)
        second = dict(malformed=0, latest_us=0)
        with redirect_stdout(io.StringIO()) as out:
            commands(root, first, second)
        row, = json.loads(out.getvalue())["commands"]
        self.assertEqual(second["malformed"], 0)
        self.assertEqual((row["kind"], row["call"], row["exit"]), ("command", start["call"], 0))
        with redirect_stdout(io.StringIO()) as out:
            commands(root, second, dict(malformed=0, latest_us=0))
        self.assertFalse(out.getvalue())
        with path.open("a") as stream:
            print(json.dumps(start | {"mode": "read"}), file=stream)
            print(json.dumps(start | {"call": None}), file=stream)
        invalid = dict(malformed=0, latest_us=0)
        with redirect_stdout(io.StringIO()) as out:
            commands(root, second, invalid)
        self.assertFalse(out.getvalue())
        self.assertEqual(invalid["malformed"], 2)

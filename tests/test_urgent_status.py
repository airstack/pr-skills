import json
import sqlite3
import subprocess
import time
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.core import mail, seats
from aos.host import config, projects
from aos.host.cli import main
from tests.base import retry_fixture_writes
from tests.test_coordination import CoordinationCase
from tests.test_host import LAUNCHER


class UrgentStatus(CoordinationCase):
    def setUp(self):
        super().setUp()
        retry_fixture_writes(self.host.store)
        self.run_as("a", "seat", "start", "owner")
        self.me = self.alias("a")

    def cli(self, *words, instance=None, error=False):
        out, err = StringIO(), StringIO()
        with (
            patch.object(projects, "resolve", return_value=self.layers),
            patch.object(Harness, "identify", return_value=instance or self.people["a"]),
            redirect_stdout(out), redirect_stderr(err),
        ):
            rc = main(list(words))
        self.assertEqual(bool(rc), error, err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_envelopes_and_order(self):
        cmd = ("seat", "protocol", "owner")
        before, err = self.cli(*cmd)
        self.assertNotIn("inbox_urgent", err)
        self.assertNotIn("inbox_urgent", json.loads(self.cli(*cmd, "--json")[0]))
        dm = self.posting("b", "send", self.me, "private")
        question = self.posting("b", "ask", self.me, "ready?")
        mention = self.posting("b", "send", "pr:1", "hello " + self.me, "--local")
        for _ in range(2):
            self.posting("b", "send", self.me, "more")
        line = f"DM {dm}, question {question}, mention {mention}, +2 more · run aos inbox to read"
        out, err = self.cli(*cmd)
        self.assertEqual(out, before)
        self.assertEqual(err.splitlines()[-1], "inbox_urgent: " + line)
        result = json.loads(self.cli(*cmd, "--json")[0])
        self.assertEqual(result["inbox_urgent"], line)
        self.assertNotIn(line, result["warnings"])
        bad = ("ack", "m99999")
        self.assertEqual(json.loads(self.cli(*bad, "--json", error=True)[1])["inbox_urgent"], line)
        self.assertEqual(self.cli(*bad, error=True)[1].splitlines()[-1], "inbox_urgent: " + line)

    def test_answer_stranded_directive(self):
        q = self.posting("a", "ask", "pr:1", "ready?", "--local")
        answer = self.posting("b", "reply", q, "yes", "--local")
        self.host.store.write(lambda tx: mail.notice(tx, self.token("a").seat, "STRANDED", urgent=True))
        dm = self.posting("b", "send", self.me, "pause")
        self.posting("b", "edit", dm, "amended")
        self.db.execute("UPDATE mail SET kind='directive' WHERE title='amended'")
        self.assertIn(f"answer {answer}, stranded m{int(answer[1:]) + 1}, directive d{dm[1:]}@2", self.cli("seat", "list")[1])

    def test_marked_child_sees_only_own_mail(self):
        self.people["b"] = replace(self.people["a"], child=True)
        self.run_as("b", "seat", "start", "reviewer", "--return-to", self.me)
        self.posting("c", "send", self.me, "parent only")
        dm = self.posting("a", "send", self.alias("b"), "review now")
        _, err = self.cli("seat", "list", instance=self.people["b"])
        self.assertTrue(err)
        self.assertEqual(err.splitlines()[-1], f"inbox_urgent: DM {dm} · run aos inbox to read")

    def test_skips(self):
        dm = self.posting("b", "send", self.me, "private")
        with patch.object(seats, "urgent_status", side_effect=AssertionError):
            self.cli("config")
            self.cli("inbox")
            self.cli("inbox", "read", dm)
            self.cli("inbox", "--seat", self.alias("b"))
            self.cli("seat", "start", "owner", "--delegated")
            self.host.invoke("seat list", self.host.registry.parsers["seat list"]([]))
        for args in (["--version"], ["setup", "--help"], ["git", "--version"], ["gh", "--version"]):
            run = subprocess.run([LAUNCHER, *args], cwd=self.cwd, capture_output=True)
            self.assertNotIn(b"inbox_urgent", run.stderr + run.stdout)

    def test_config(self):
        self.posting("b", "send", self.me, "private")
        for file, data, enabled in [
            ("runtime.jsonc", {"urgent_status": False}, False),
            ("runtime.local.jsonc", {"urgent_status": True}, True),
            ("runtime.local.jsonc", {"roles": {"owner": {"urgent_status": True}}}, True),
            ("runtime.local.jsonc", {"urgent_status": True, "roles": {"owner": {"urgent_status": False}}}, False),
        ]:
            (self.config / file).write_text(json.dumps(data))
            self.layers = projects.resolve(self.cwd)
            key = "runtime." + ("roles.owner." if "roles" in data else "") + "urgent_status"
            result = json.loads(self.cli("config", "--json")[0])["result"]
            self.assertTrue(result["sources"][key].endswith(file))
            with patch.object(seats, "urgent_status", wraps=seats.urgent_status) as read:
                self.assertEqual("inbox_urgent" in self.cli("seat", "list")[1], enabled)
                self.assertEqual(read.call_count, int(enabled))
        for bad in ({"urgent_status": 1}, {"roles": {"owner": {"urgent_status": "no"}}}):
            with self.assertRaises(ValueError):
                config.validate("runtime", bad)

    def test_busy(self):
        self.posting("b", "send", self.me, "private")
        with patch.object(seats, "urgent_status", side_effect=sqlite3.OperationalError("database is locked")) as read:
            self.assertNotIn("inbox_urgent", self.cli("seat", "list", "--json")[0])
            read.assert_called_once()
        self.assertEqual(self.row("PRAGMA busy_timeout")[0], 0)

    def test_status_during_batch(self):
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        dm = self.posting("b", "send", self.me, "still open")
        self.run_as("a", "inbox")
        future = self.arm("a", "--timeout", "5", "--batch-window", "2")
        start = time.monotonic()
        self.posting("b", "send", "pr:1", "routine", "--local")

        def state():
            return self.db.execute(
                """SELECT counter,delivered,shown_at,w.token,w.deadline FROM seats s
                   JOIN waits w ON w.seat=s.id JOIN obligations o ON o.seat=s.id ORDER BY o.seq"""
            ).fetchall()

        before = state()
        self.assertEqual(len(before), 2)
        for _ in range(12):
            self.assertIn("DM " + dm, self.cli("seat", "list")[1])
        self.assertEqual(state(), before)
        self.assertFalse(future.done())
        self.assertIn("routine", future.result(3))
        self.assertAlmostEqual(time.monotonic() - start, 2, delta=0.6)

import json
import sqlite3
import subprocess
import time
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.core import claims, mail, seats, waits
from aos.host import config, doctor, projects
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

    def lead(self, minutes=42):
        self.run_as("b", "seat", "start", "director")
        token = self.token("b")
        self.db.execute("UPDATE seats SET started=started-? WHERE id=?", (minutes * 60, token.seat))
        self.db.execute("""INSERT INTO assignments(id,board,lane,status,claimant)
                           VALUES('job','main','x','claimed',?)""", (self.token("a").seat,))
        return token

    def test_lead_status(self):
        token = self.lead(14)

        def command(*args):
            return self.cli("seat", "list", *args, instance=self.people["b"])

        self.assertNotIn("no_wait", command()[1])
        self.db.execute("UPDATE seats SET started=started-60 WHERE id=?", (token.seat,))
        line = "no wait recorded · run aos seat start director, then aos inbox --wait in the background"
        self.assertEqual(command()[1].splitlines()[-1], "no_wait: " + line)
        self.assertEqual(json.loads(command("--json")[0])["no_wait"], line)
        self.db.execute("UPDATE assignments SET status='done'")
        self.assertNotIn("no_wait", command()[1])
        self.posting("a", "send", self.alias("b"), "check")
        err = command()[1].splitlines()
        self.assertTrue(err[-2].startswith("inbox_urgent:"))
        self.assertEqual(err[-1], "no_wait: " + line)
        original = waits.no_wait_status

        def outside_write(db, *args):
            self.assertFalse(db.in_transaction)
            return original(db, *args)

        with patch.object(waits, "no_wait_status", side_effect=outside_write):
            self.assertIn("no_wait", self.cli("inbox", instance=self.people["b"])[1])
        with patch.object(waits, "no_wait_status", side_effect=AssertionError):
            self.cli("seat", "list")
            command("--operator")
            with patch("aos.host.registry.in_hook", True):
                command()
            self.cli("inbox", "--seat", self.me, instance=self.people["b"])
            for args in [("seat", "start", "director"), ("inbox", "--wait", "--timeout", "0.01")]:
                for flags in [("--dry-run",), ()]:
                    self.cli(*args, *flags, instance=self.people["b"])

    def test_wakes_do_not_reset_wait_clock(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        token = self.lead()
        waits.mark_wait(self.db, token.seat)

        def status():
            return self.cli("seat", "list", instance=self.people["b"])[1]

        for turn, minutes in enumerate((20, 30, 40), 2):
            self.db.execute("UPDATE leases SET holder=? WHERE kind='last-wait'", (time.time() - minutes * 60,))
            process = claims.identity() if minutes == 40 else f"old/ns/{turn}/1"
            self.people["b"] = replace(self.people["b"], process=process)
            self.run_as("b", "seat", "start", "director")
            previous, token = token, self.token("b")
            self.assertEqual(token.seat, previous.seat)
            self.assertNotEqual(token.execution, previous.execution)
            self.assertIn(f"no_wait: none for {minutes} min", status())

        self.run_as("b", "inbox", "--wait", "--timeout", "0.01")
        self.assertNotIn("no_wait", status())
        self.db.execute("UPDATE leases SET holder=holder-840 WHERE kind='last-wait'")
        self.assertNotIn("no_wait", status())
        self.db.execute("UPDATE leases SET holder=holder-60 WHERE kind='last-wait'")
        self.assertIn("no_wait: none for 15 min", status())

    def test_wait_clock(self):
        token = self.lead()

        def arm(tx):
            return waits.arm(tx, token, {}, 3600, 0, True, claims.identity())

        def status():
            return self.cli("seat", "list", instance=self.people["b"])[1]

        self.host.store.write(arm)
        self.db.execute("UPDATE waits SET process='old/namespace/1/0'")
        self.assertNotIn("no_wait", status())
        self.db.execute("UPDATE waits SET process=?", (claims.identity(),))
        self.db.execute("UPDATE leases SET holder=? WHERE kind='last-wait'", (time.time() - 1200,))
        self.assertNotIn("no_wait", status())
        self.db.execute("UPDATE waits SET process='old/namespace/1/0'")
        self.assertIn("no_wait: none for 20 min", status())
        w = self.host.store.write(arm)
        self.db.execute("UPDATE leases SET holder=0 WHERE kind='last-wait'")
        self.host.store.write(lambda tx: waits.finish(tx, replace(w, deadline=0)))
        self.assertFalse(self.row("SELECT 1 FROM waits"))
        self.assertNotIn("no_wait", status())

    def test_no_wait_setting(self):
        self.lead()
        for shared, override, enabled in [(False, {}, False), (False, {"no_wait_status": True}, True),
                                          (True, {"no_wait_status": False}, False)]:
            self.layers["runtime"].update(no_wait_status=shared, roles={"director": override}, urgent_status=False)
            with patch.object(waits, "no_wait_status", wraps=waits.no_wait_status) as read:
                err = self.cli("seat", "list", instance=self.people["b"])[1]
                self.assertEqual("no_wait" in err, enabled)
                self.assertEqual(read.call_count, int(enabled))
        for bad in ({"no_wait_status": 1}, {"roles": {"director": {"no_wait_status": "no"}}}):
            with self.assertRaises(ValueError):
                config.validate("runtime", bad)

    def test_paused_lead(self):
        token = self.lead()
        self.db.execute("""INSERT INTO threads(seat,provider,thread,availability,status)
                           VALUES(?,'t3','fixture','paused','idle')""", (token.seat,))
        report = self.run_as("a", "report", "board:main")
        self.assertIn(self.alias("b") + " · director · paused", report)
        self.assertIn("open work, no waiter · needs attention", report)
        problems = []
        doctor.state(self.layers, {}, lambda msg, action: problems.append((msg, action)))
        self.assertIn((self.alias("b") + " paused · open work, no waiter",
                       "aos seat start director, then aos inbox --wait in the background"), problems)

    def test_timed_out_wait_names_its_cause(self):
        lead = self.lead()
        self.run_as("a", "seat", "start", "owner")
        self.run_as("c", "seat", "start", "coordinator")
        owner, parent = self.token("a").seat, self.token("c").seat
        self.db.execute("""INSERT INTO threads(seat,provider,thread,availability,status)
                           VALUES(?,'t3','fixture','paused','waiting')""", (owner,))
        line = self.alias("a") + " · paused"

        def wait():
            return self.run_as("b", "inbox", "--wait", "--timeout", "0")

        # The supervisor sees a paused seat that has no other active parent.
        for supervisor in (None, lead.seat):
            self.db.execute("UPDATE seats SET parent=? WHERE id=?", (supervisor, owner))
            self.assertIn(line, wait())
        self.db.execute("UPDATE seats SET parent=? WHERE id=?", (parent, owner))
        text = wait()
        self.assertNotIn(line, text)
        self.assertRegex(text.splitlines()[1], r"^Wait timed out after \d+[ms] · start it again while you hold work$")
        # Trouble still reaches the supervisor.
        self.db.execute("UPDATE threads SET availability='waiting' WHERE seat=?", (owner,))
        self.assertIn(self.alias("a") + " · waiting", wait())
        self.db.execute("UPDATE threads SET availability='paused' WHERE seat=?", (owner,))
        self.db.execute("UPDATE seats SET retired=1 WHERE id=?", (parent,))
        self.assertIn(line, wait())
        self.posting("a", "send", self.alias("b"), "news")
        self.assertNotIn("timed out", self.run_as("b", "inbox", "--wait", "--timeout", "5", "--batch-window", "0"))

    def test_routed_lane_and_children(self):
        token = self.lead()
        self.layers["project"]["routing"].update(board="chief", lane="director")
        self.db.execute("UPDATE memberships SET lane='y' WHERE seat=?", (token.seat,))

        def reminded():
            return "no_wait" in self.cli("seat", "list", instance=self.people["b"])[1]

        self.assertFalse(reminded())
        self.db.execute("UPDATE assignments SET lane='y'")
        self.assertTrue(reminded())
        self.db.execute("UPDATE assignments SET status='done'")
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.alias("b"))
        self.assertTrue(reminded())
        self.run_as("c", "seat", "retire")
        self.assertFalse(reminded())
        self.run_as("b", "inbox", "follow", "pr:1", "--until", "merged")
        self.assertTrue(reminded())

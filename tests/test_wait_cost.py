"""The cost and the schedule of an idle wait in a project with a long history."""

import json
import os
import time
from unittest.mock import Mock, patch

from aos.core import router
from aos.host import duties
from aos.host.duties import Duties, SCAN_SECONDS
from tests.test_coordination import CoordinationCase

RETIRED = 1500


class WaitCost(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.run_as("a", "seat", "start", "director")
        now = time.time()
        self.db.execute("UPDATE maintenance SET swept=?,backed=?,probe_due=?", (now, now, now + 3600))
        self.path = self.host.store.root / "state/duty.scan"

    def duties(self):
        """A wait whose workers never finish."""
        result = Duties(self.host)
        result.checkpoint_at = float("inf")

        def occupy(key, inspection=None):
            result.active[key] = (Mock(**{"poll.return_value": None}), float("inf"))

        result.launch = Mock(side_effect=occupy)
        return result

    def scans(self, wait):
        """Whether the next tick runs the scans."""
        with patch.object(wait, "turn", return_value=False) as turn:
            wait.tick()
        return turn.call_args.kwargs["scan"]

    def age(self, seconds=SCAN_SECONDS):
        at = time.time() - seconds
        os.utime(self.path, (at, at))

    def feed(self, key, topic, due, observed=None):
        self.db.execute("INSERT INTO topics(id,address,ended_at) VALUES(?,?,?)", (topic, topic, observed))
        self.db.execute("INSERT INTO sources VALUES(?,1,1,?)", (key, due))
        self.db.execute(
            "INSERT INTO feeds(id,spec,topic,observed,coverage) VALUES(?,?,?,?,?)",
            (key, json.dumps({"provider": "fake-github", "host": "example.invalid"}), topic, observed,
             "complete" if observed else "unknown"),
        )

    def history(self):
        now = time.time()
        self.db.execute("BEGIN")
        for i in range(RETIRED):
            seat = f"old{i}"
            self.db.execute(
                "INSERT INTO seats(id,alias,number,role,last_seen,retired,auto_memberships) VALUES(?,?,?,'owner',1,2,'[]')",
                (seat, f"@old-{i}", 1000 + i))
            execution = self.db.execute(
                "INSERT INTO executions(seat,generation,instance,started) VALUES(?,1,'[]',1)", (seat,)).lastrowid
            self.db.execute("UPDATE seats SET execution=? WHERE id=?", (execution, seat))
            self.db.execute(
                """INSERT INTO threads(seat,provider,thread,project,availability,refreshed_at)
                   VALUES(?,'t3',?,'p','dormant',?)""", (seat, seat, now))
            self.feed(f"feed{i}", f"pr:{1000 + i}", 1, now)
            message = f"notice{i}"
            self.db.execute("INSERT INTO messages VALUES(?,?,?,1)", (message, -i - 1, f"pr:{1000 + i}"))
            self.db.execute("INSERT INTO revisions VALUES(?,1,NULL,?,'inbox.sent',0)", (message, message))
            self.db.execute(
                """INSERT INTO directives(subject,rev,board,lane,scope,kind,event)
                   VALUES(?,1,'main','','board','notice',?)""", (message, message))
        self.db.execute("INSERT INTO thread_polls VALUES('t3','p',?,60)", (now + 3600,))
        self.db.execute("COMMIT")

    def steps(self, work):
        """SQLite operations. Unlike processor time, they do not depend on the load of the machine."""
        count = 0

        def step():
            nonlocal count
            count += 1

        self.db.set_progress_handler(step, 100)
        try:
            work()
        finally:
            self.db.set_progress_handler(None, 0)
        return count * 100

    def test_idle_wait_does_not_pay_for_retired_seats(self):
        self.history()
        wait = self.duties()
        scan = self.steps(wait.tick)
        wait.launch.assert_not_called()
        # One pass over the history. A scan per feed of all directives needs millions.
        self.assertGreater(scan, RETIRED)
        self.assertLess(scan, 200 * RETIRED)
        self.assertFalse(self.scans(wait))
        self.assertLess(self.steps(wait.tick), 1000)

    def test_waits_share_the_schedule_and_survive_the_loss_of_one(self):
        first, second = self.duties(), self.duties()
        self.assertTrue(self.scans(first))
        self.assertFalse(self.scans(second))
        self.age()
        self.assertTrue(self.scans(second))
        self.age()
        # A wait that dies in its turn holds nothing.
        with patch.object(first, "turn", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            first.tick()
        self.assertFalse(self.scans(second))
        self.age()
        self.assertTrue(self.scans(second))
        # The clock went back.
        self.age(-60)
        self.assertTrue(self.scans(second))

    def test_wait_scans_each_time_without_the_schedule_file(self):
        wait = self.duties()
        with patch.object(duties.os, "open", side_effect=PermissionError):
            self.assertTrue(self.scans(wait))
            self.assertTrue(self.scans(wait))

    def test_backlog_does_not_wait_for_the_schedule(self):
        for i in range(3):
            self.feed(f"due{i}", f"pr:{i + 1}", 1)
        first, second = self.duties(), self.duties()
        first.tick()
        first.tick()
        self.assertEqual(sorted(first.active), ["due0", "due1"])
        # The first wait is full. The schedule stays open for the others.
        first.tick()
        self.db.execute("UPDATE sources SET due=9e9 WHERE id IN ('due0','due1')")
        second.tick()
        self.assertEqual(list(second.active), ["due2"])
        self.db.execute("UPDATE sources SET due=9e9")
        second.tick()
        self.assertFalse(self.scans(second))
        # The finished worker can leave the next page.
        second.active["due2"][0].poll.return_value = 0
        self.assertTrue(self.scans(second))
        self.assertFalse(self.scans(second))

    def test_cheap_duties_run_while_the_schedule_is_closed(self):
        wait = self.duties()
        wait.tick()
        self.assertFalse(self.scans(wait))
        self.db.execute("UPDATE maintenance SET swept=0")
        with patch.object(router, "deliver_directives") as deliver:
            wait.tick()
        deliver.assert_called_once()
        wait.checkpoint_at = 0
        with patch.object(duties, "checkpoint_due", return_value=True):
            wait.tick()
        self.assertEqual(list(wait.active), ["sweep", None])

    def test_mail_arrives_while_the_schedule_is_closed(self):
        self.run_as("b", "seat", "start", "owner")
        waiting = self.arm("b", "--timeout", "20", "--batch-window", "0")
        end = time.monotonic() + 10
        while not self.path.exists() or not self.path.stat().st_mtime:
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        self.age(0)
        sent = time.monotonic()
        self.run_as("a", "inbox", "send", self.alias("b"), "hello from the lead")
        self.assertIn("hello from the lead", waiting.result(10))
        self.assertLess(time.monotonic() - sent, SCAN_SECONDS)

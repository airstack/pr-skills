"""The cost and the schedule of an idle wait in a project with a long history."""

import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from unittest.mock import Mock, patch

from aos.core import claims, router
from aos.core.store import Failure
from aos.host import duties, poll
from aos.host.cli import Host
from aos.host.duties import Duties, RESERVE_SECONDS, RESERVE_WAIT, SCAN_SECONDS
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

    def race(self, count):
        """Let `count` waits with their own connections look for work at the same time. Return the started jobs."""
        started, problems = [], []
        gate = threading.Barrier(count)

        def popen(command, **_):
            started.append(json.loads(command[-1]))
            return Mock(**{"poll.return_value": None, "pid": 1})

        def run():
            host = Host(self.host.layers)
            try:
                wait = Duties(host)
                wait.helper = Mock(**{"poll.return_value": None})
                wait.checkpoint_at = float("inf")
                wait.threads_due = lambda **_: False
                gate.wait(20)
                for _ in range(4):
                    wait.turn()
            except BaseException as exc:
                problems.append(exc)
            finally:
                host.close()

        with patch("aos.host.duties.subprocess.Popen", popen):
            waits = [threading.Thread(target=run) for _ in range(count)]
            for wait in waits:
                wait.start()
            for wait in waits:
                wait.join(60)
        self.assertEqual(problems, [])
        return started

    def test_each_due_source_starts_one_worker(self):
        self.feed("one", "pr:1", 1)
        self.assertEqual([job["key"] for job in self.race(12)], ["one"])
        # Its worker has not started yet. Other waits must take other work.
        self.feed("two", "pr:2", 1)
        self.feed("three", "pr:3", 1)
        self.assertCountEqual([job["key"] for job in self.race(12)], ["two", "three"])

    def test_worker_takes_over_its_reservation(self):
        self.feed("one", "pr:1", 1)
        job, = self.race(2)
        store = self.host.store
        self.assertIsNone(poll.claim(store, "one", 45))
        self.assertIsNone(poll.claim(store, "one", 45, "reserved:other"))
        lease, _ = poll.claim(store, "one", 45, job["reserved"])
        self.assertGreater(lease.until, time.monotonic() + RESERVE_SECONDS)
        # A second worker with the same token comes too late.
        self.assertIsNone(poll.claim(store, "one", 45, job["reserved"]))

    def test_dead_worker_frees_its_source_early(self):
        self.feed("one", "pr:1", 1)
        self.assertEqual(len(self.race(2)), 1)
        until = self.db.execute("SELECT until FROM leases WHERE kind='poll' AND key='one'").fetchone()[0]
        self.assertLessEqual(until, time.monotonic() + min(RESERVE_SECONDS, self.host.policy.lease))
        self.assertEqual(self.race(2), [])
        self.db.execute("UPDATE leases SET until=? WHERE kind='poll'", (time.monotonic(),))
        self.assertEqual(len(self.race(2)), 1)

    def test_batch_starts_one_worker(self):
        now = time.time()
        for number in range(3):
            self.feed(f"s{number}", f"pr:{number}", 1)
        with patch("aos.core.polling.BATCHABLE", "1"):
            jobs = self.race(6)
        self.assertEqual([job["batch"] for job in jobs], [True])
        self.assertTrue(jobs[0]["reserved"])
        self.assertLess(time.time() - now, 60)

    def test_other_jobs_start_one_worker(self):
        from aos.host import actions

        self.db.execute("INSERT INTO actions(id,board,subject,action,provider,created,inspect_due) "
                        "VALUES('op','main','pr:1','pr approve','fake-github',1,1)")
        self.db.execute("INSERT INTO attempts(operation,number,generation,status,sender,intent,until,boot) "
                        "VALUES('op',1,1,'uncertain','x','{}',0,'x')")
        job, = self.race(6)
        self.assertEqual((job["key"], job["inspection"]), ("op", "op"))
        with patch.object(actions, "inspect") as inspect:
            actions.recover(self.host.store, None, "op", self.host.policy)
            inspect.assert_not_called()
            actions.recover(self.host.store, None, "op", self.host.policy, job["reserved"])
            inspect.assert_called_once()

    def quiet(self):
        wait = self.duties()
        wait.helper = Mock(**{"poll.return_value": None})
        wait.threads_due = lambda **_: False
        return wait

    def test_locked_database_ends_the_turn_soon(self):
        for number in range(8):
            self.feed(f"s{number}", f"pr:{number}", 1)
        wait = self.quiet()
        tries = []
        original = wait.reserve

        def lock_first(*args):
            # The turn has done its own writes. Now another process keeps the database.
            if not other.in_transaction:
                other.execute("BEGIN IMMEDIATE")
            tries.append(time.monotonic())
            return original(*args)

        with closing(sqlite3.connect(self.host.store.path, isolation_level=None)) as other:
            with patch.object(wait, "reserve", lock_first):
                wait.turn()
            self.assertLess(time.monotonic() - tries[0], RESERVE_WAIT + 1)
            self.assertEqual(len(tries), 1)
            wait.launch.assert_not_called()
            other.execute("ROLLBACK")
        wait.turn()
        wait.launch.assert_called_once()

    def test_checkpoint_is_reserved_and_retried_soon(self):
        wait, store = self.quiet(), self.host.store
        seconds = self.host.layers["machine"]["checkpoint_seconds"]
        with patch("aos.host.duties.checkpoint_due", return_value=True):
            for outcome in (None, False):
                wait.checkpoint_at = 0
                with patch.object(wait, "reserve", return_value=outcome):
                    wait.turn()
                self.assertLess(wait.checkpoint_at - time.monotonic(), SCAN_SECONDS + 1)
            wait.launch.assert_not_called()
            wait.checkpoint_at = 0
            wait.turn()
            wait.launch.assert_called_once()
            self.assertGreater(wait.checkpoint_at - time.monotonic(), seconds - 5)
            with patch.object(store, "checkpoint") as run:
                duties.checkpoint(store, store.project, seconds)
                run.assert_not_called()
                duties.checkpoint(store, store.project, seconds, wait.reserved[None])
                run.assert_called_once()

    def test_carrier_takes_over_its_reservation(self):
        from aos.core import fallback

        wait, store = self.quiet(), self.host.store
        self.assertTrue(wait.reserve("fallback", "carry", store.project))
        carrier = Mock(SECONDS=1)
        with patch.object(fallback, "tidy") as tidy, patch.object(fallback, "outages", return_value=[]):
            fallback.run(store, "hub", carrier, None, "auto")
            tidy.assert_not_called()
            fallback.run(store, "hub", carrier, None, "auto", wait.reserved["fallback"])
            tidy.assert_called_once()

    def test_late_worker_cannot_take_a_newer_reservation(self):
        self.feed("one", "pr:1", 1)
        old, = self.race(2)
        self.db.execute("UPDATE leases SET until=? WHERE kind='poll'", (time.monotonic(),))
        new, = self.race(2)
        store = self.host.store
        self.assertIsNone(poll.claim(store, "one", 45, old["reserved"]))
        self.assertTrue(poll.claim(store, "one", 45, new["reserved"]))

    def test_busy_database_keeps_the_job_and_the_wait(self):
        self.feed("one", "pr:1", 1)
        wait = self.quiet()
        with patch.object(claims, "acquire", side_effect=Failure("STATE_BUSY")):
            wait.turn()
        wait.launch.assert_not_called()
        wait.turn()
        wait.launch.assert_called_once()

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

    def test_wait_keeps_its_own_schedule_without_a_usable_file(self):
        def closed(path):
            path.touch()
            os.link(path, path.with_name("other"))

        target = self.path.with_name("target")
        target.touch()
        os.utime(target, (1, 1))
        for make in (os.mkfifo, closed, lambda path: path.symlink_to(target), os.mkdir):
            self.path.unlink(missing_ok=True)
            make(self.path)
            wait = self.duties()
            self.assertTrue(self.scans(wait))  # A pipe without a reader must not block.
            self.assertFalse(self.scans(wait))
            wait.scan_at = 0
            # Something else keeps the file new. That must not stop the scans.
            os.utime(self.path, follow_symlinks=False)
            self.assertTrue(self.scans(wait))
        self.assertEqual(target.stat().st_mtime, 1)

    def test_full_wait_does_not_scan_each_turn(self):
        for i in range(3):
            self.feed(f"due{i}", f"pr:{i + 1}", 1)
        wait = self.duties()
        wait.tick()
        wait.tick()
        self.assertEqual(len(wait.active), wait.slots)
        with patch.object(duties.waits, "duties") as supervise:
            for _ in range(20):
                wait.tick()
            supervise.assert_not_called()
            self.assertTrue(self.duties().scan_due())  # Another wait can take the rest.
            wait.scan_at = 0
            wait.tick()
            wait.tick()
            supervise.assert_called_once()

    def test_worker_that_ends_during_a_turn_causes_a_scan(self):
        wait = self.duties()
        self.assertTrue(self.scans(wait))
        self.feed("due", "pr:1", 1)
        child = Mock(**{"poll.side_effect": [None, 0]})
        wait.active["page"] = (child, float("inf"))
        wait.tick()
        self.assertIn("page", wait.active)
        wait.tick()
        self.assertEqual(list(wait.active), ["due"])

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

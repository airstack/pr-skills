import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from aos.adapters.fake import Fake
from aos.core import claims, content, location, router, seats, sync, mail
from aos.core import store as limits
from aos.core.store import Failure, Store
from aos.host import poll
from aos.host import sync as delivery
from aos.host.wait import wait
from aos.observe import reader
from aos.sdk import Destination
from tests.base import Case, retry_fixture_writes, settle

DEST = Destination("fake-github", "one", "pr:1", "pr.comment")
POLICY = sync.Policy(backoff=0.05, lease=5, request=3, retries=5)


class Recovery(Case):
    def setUp(self):
        super().setUp()
        retry_fixture_writes(self.store)
        self.fake = Fake(self.root)
        self.providers = {"fake-github": self.fake}

    def post(self, **kw):
        return delivery.send(
            self.store,
            self.providers,
            DEST,
            policy=POLICY,
            body=b"first",
            launch=False,
            **kw,
        )

    def test_stalled_history_cli_exit(self):
        # The command deliberately exits without joining the stopped writer.
        code = """
import os,signal,sys
from pathlib import Path
from aos.core.store import Store
from aos.observe.store import Writer
root=Path(sys.argv[1])
writer=Writer(root)
state=Store(root,'p7',writer)
state.write(lambda tx:tx.event('assignment.claimed','subject'))
os.kill(writer.worker.pid,signal.SIGSTOP)
os.waitpid(writer.worker.pid,os.WUNTRACED)
print(writer.worker.pid,flush=True)
state.write(lambda tx:tx.event('assignment.claimed','second'))
writer.close()
state.close()
"""
        with subprocess.Popen(
            [sys.executable, "-c", code, str(self.root)],
            stdout=subprocess.PIPE,
            text=True,
        ) as proc:
            pid = int(proc.stdout.readline())
            try:
                self.assertEqual(proc.wait(timeout=10), 0)
                self.assertIn("T (stopped)", Path(f"/proc/{pid}/status").read_text())
            finally:
                os.kill(pid, signal.SIGKILL)
        self.assertEqual(reader.status(self.store)["high"], 2)

    def test_deadline_and_attempt_limits(self):
        now = time.monotonic()
        with (
            patch("aos.core.store.now", return_value=now),
            patch("aos.host.sync.time", wraps=time) as clock,
        ):
            clock.monotonic.return_value = now
            result = self.post(deadline=now + 0.055)
        self.assertEqual(result["status"], "queued")
        self.assertIsNone(sync.latest(self.db, result["operation"]))
        delivery.drain(self.store, self.providers, POLICY)
        self.assertEqual(sync.latest(self.db, result["operation"]).status, "confirmed")
        self.fake.control.write_text("down")
        self.post()
        delivery.drain(self.store, self.providers, replace(POLICY, age=0.001))
        self.assertEqual(
            self.db.execute(
                "SELECT stop FROM outbox WHERE stop IS NOT NULL"
            ).fetchone()[0],
            "age",
        )
        self.assertIsNone(delivery.ensure(self.store, self.providers, POLICY))

    def test_partial_listing_and_copied_marker(self):
        self.fake.control.write_text("lost")
        result = self.post()
        attempt = sync.latest(self.db, result["operation"])
        self.fake.control.write_text("partial")
        self.assertEqual(self.fake.inspect(attempt).status, "uncertain")
        self.fake.control.write_text("online")
        with closing(sqlite3.connect(self.fake.path)) as db:
            db.execute(
                "UPDATE posts SET intent=?", (attempt.intent.replace("pr:1", "pr:3"),)
            )
            db.commit()
        self.assertEqual(self.fake.inspect(attempt).status, "uncertain")

    def test_expiry_and_live_sender(self):
        self.fake.control.write_text("down")
        now = time.time()
        with patch("time.time", return_value=now) as clock:
            self.post(expires=now + 10)
            self.fake.control.write_text("online")
            clock.return_value += 11
            delivery.drain(self.store, self.providers, POLICY)
        self.assertEqual(
            self.db.execute("SELECT stop FROM outbox").fetchone()[0], "expired"
        )
        self.assertFalse(self.fake.path.exists())

    def test_helper_races_and_fence(self):
        self.fake.control.write_text("down")
        result = self.post()
        holder = claims.identity()
        with patch("aos.core.claims.time") as clock:
            clock.monotonic.return_value = time.monotonic() - 10
            first = self.store.write(
                lambda tx: claims.acquire(tx, "sync", "p7", holder, 1)
            )
        second = self.store.write(
            lambda tx: claims.acquire(tx, "sync", "p7", holder, POLICY.lease)
        )
        with self.assertRaisesRegex(Failure, "FENCED"):
            first.check(self.db)
        self.store.write(lambda tx: second.renew(tx.db, 0))
        self.fake.control.write_text("online")
        helpers = [
            delivery.ensure(self.store, self.providers, POLICY) for i in range(8)
        ]
        self.assertEqual(sum(child is not None for child in helpers), 1)
        for child in helpers:
            if child:
                self.assertEqual(child.wait(timeout=15), 0)
        self.assertEqual(sync.latest(self.db, result["operation"]).status, "confirmed")
        with closing(sqlite3.connect(self.fake.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 1)

    def test_wait_replaces_killed_helper(self):
        self.fake.control.write_text("down")
        result = self.post()
        child = delivery.ensure(self.store, self.providers, POLICY)
        end = time.monotonic() + 3
        while not self.db.execute("SELECT 1 FROM leases WHERE kind='sync'").fetchone():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        child.kill()
        child.wait(timeout=2)
        self.fake.control.write_text("online")
        workers = []

        def duty():
            proc = delivery.ensure(self.store, self.providers, POLICY)
            if proc:
                workers.append(proc)

        wait(self.store, "a", 1, time.monotonic() + 10, duty, cancel=lambda: bool(workers))
        for worker in workers:
            worker.wait(timeout=15)
        self.assertEqual(sync.latest(self.db, result["operation"]).status, "confirmed")

    def test_frozen_publication(self):
        worker = subprocess.Popen(
            [
                sys.executable,
                "-c",
                """
import os,signal,sys
from pathlib import Path
from tests.test_recovery import Store,content,router,mail
store=Store(Path(sys.argv[1]),"p7")
from aos.plugins.inbox import Policy
store.routing=Policy()
with content.publish(store,"frozen",0,b"body",(b"attached",)) as files:
    os.kill(os.getpid(),signal.SIGSTOP)
    store.write(lambda tx:router.message(tx,"frozen",0,"pr:1",files,mail.fixture_post("pr:1")))
store.close()
""",
                str(self.root),
            ]
        )
        pid = worker.pid
        os.waitpid(pid, os.WUNTRACED)
        try:
            for file in (self.root / "messages").glob("*/*"):
                os.utime(file, (1, 1))
            content.collect(self.store)
        finally:
            os.kill(pid, signal.SIGCONT)
            worker.wait(timeout=5)
        self.assertEqual(
            {
                content.read(self.store, r[0])
                for r in self.db.execute("SELECT id FROM files")
            },
            {b"body", b"attached"},
        )
        with content.publish(self.store, "orphan", 0, b"old") as files:
            path = self.root / files[0].name
        with (self.root / "messages/gc").open("ab") as guard:
            fcntl.flock(guard, fcntl.LOCK_SH)
            content.collect(self.store, 0)
            self.assertTrue(path.exists())
        content.collect(self.store, 0)
        self.assertFalse(path.exists())

    def test_bounds_and_remote_mount(self):
        sidecar = Path(str(self.store.path) + "-wal")
        with patch.object(
            location, "mounts", return_value={Path("/"): "ext4", sidecar: "nfs4"}
        ):
            with self.assertRaisesRegex(ValueError, "local home"):
                Store(self.root, "p7")
        self.db.execute("INSERT INTO sources VALUES('s',0,0,0)")
        page = [
            dict(
                provider="fake",
                host="local",
                resource="pr:1",
                object=str(i),
                version="1",
            )
            for i in range(33)
        ]
        poll.apply(self.store, *poll.claim(self.store, "s", 1), page)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM observations").fetchone()[0], 33
        )
        self.assertEqual(
            self.db.execute("SELECT cursor FROM sources WHERE id='s'").fetchone()[0], 1
        )
        self.db.executemany(
            "INSERT INTO seats(id) VALUES(?)", [(str(i),) for i in range(255)]
        )
        self.db.executemany(
            "INSERT INTO subscriptions(topic,seat,condition,baseline) VALUES('pr:1',?,'merged',0)",
            [(str(i),) for i in range(255)],
        )
        with content.publish(self.store, "m", 0, b"body") as files:
            with self.assertRaisesRegex(Failure, "BUDGET"):
                self.store.write(
                    lambda tx: router.message(
                        tx, "m", 0, "pr:1", files, mail.fixture_post("pr:1")
                    )
                )
        self.assertFalse(
            self.db.execute("SELECT 1 FROM messages WHERE id='m'").fetchone()
        )

    def test_swap_no_redirect_and_stuck(self):
        self.fake.control.write_text("down")
        result = self.post()
        delivery.drain(
            self.store,
            {"gitlab": Fake(self.root, "gitlab")},
            replace(POLICY, retries=2),
        )
        intent, stop = self.db.execute(
            "SELECT intent,stop FROM outbox WHERE id=?", (result["operation"],)
        ).fetchone()
        self.assertEqual(json.loads(intent)["provider"], "fake-github")
        self.assertIn("missing dependency", stop)
        self.assertFalse(self.fake.path.exists())


class DutiesTests(Case):
    def test_checkpoint_schedule_is_shared(self):
        from types import SimpleNamespace
        from aos.host.duties import Duties

        host = SimpleNamespace(store=self.store, layers={"machine": {"checkpoint_seconds": 30}})
        self.store.write(lambda tx: claims.acquire(tx, "x", "x", claims.identity(), 1))
        first, second = Duties(host), Duties(host)
        os.utime(self.store.path)
        self.assertFalse(first.checkpoint_due())
        for stamp in (time.time() - 31, time.time() + 9999):  # A clock can move back.
            os.utime(self.store.path, (stamp, stamp))
            self.assertTrue(first.checkpoint_due())
            self.assertTrue(second.checkpoint_due())
            self.assertFalse(self.store.checkpoint()["blocked"])
            self.assertFalse(first.checkpoint_due())
            self.assertFalse(second.checkpoint_due())
            self.store.write(lambda tx: claims.acquire(tx, "x", str(stamp), claims.identity(), 1))

    def test_blocked_checkpoint_waits_for_its_next_turn(self):
        from aos.host import duties

        with closing(Store(self.root, "p7")) as reader, reader.read() as db:
            db.execute("SELECT count(*) FROM sources").fetchone()
            self.store.write(lambda tx: claims.acquire(tx, "x", "x", claims.identity(), 1))
            os.utime(self.store.path, (0, 0))
            with patch.object(self.store, "checkpoint", wraps=self.store.checkpoint) as run:
                duties.checkpoint(self.store, "p7", 30)
                duties.checkpoint(self.store, "p7", 30)
            run.assert_called_once()
            self.assertFalse(duties.checkpoint_due(self.store, 30))
        lease = self.store.write(lambda tx: claims.acquire(tx, "checkpoint", "p7", claims.identity(), 5))
        self.assertTrue(lease)  # The job gave its lease back.

    def test_checkpoint_shrinks_a_large_log_after_readers_leave(self):
        with closing(Store(self.root, "p7")) as reader:
            with reader.read() as db:
                db.execute("SELECT count(*) FROM sources").fetchone()
                self.store.write(lambda tx: claims.acquire(tx, "x", "x", claims.identity(), 1))
                held = self.store.checkpoint(limit=0, tries=1)
                self.assertTrue(held["blocked"])
                self.assertGreater(held["bytes"], 0)
                self.store.write(lambda tx: claims.acquire(tx, "x", "y", claims.identity(), 1))
        self.assertEqual(self.store.checkpoint(limit=0)["bytes"], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM leases WHERE kind='x'").fetchone()[0], 2)
        self.assertEqual(self.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_slow_checkpoint_does_not_stop_the_turn(self):
        from aos.host import duties

        self.store.write(lambda tx: claims.acquire(tx, "x", "x", claims.identity(), 1))
        for lease, slow in ((0, 0.05), (duties.CHECKPOINT_LEASE, 6)):
            os.utime(self.store.path, (0, 0))
            clock = time.monotonic
            shift = []

            def run(clock=clock, shift=shift, slow=slow):
                shift.append(slow)

            with (patch.object(duties, "CHECKPOINT_LEASE", lease), patch.object(self.store, "checkpoint", run),
                  patch.object(claims.time, "monotonic", lambda clock=clock, shift=shift: clock() + sum(shift))):
                duties.checkpoint(self.store, "p7", 30)
            self.assertEqual(shift, [slow])

    def test_checkpoint_shrinks_a_log_between_short_reads(self):
        from aos.core import store as core

        self.store.write(lambda tx: claims.acquire(tx, "x", "x", claims.identity(), 1))
        reader = self.enterContext(closing(Store(self.root, "p7")))
        reader.db.execute("BEGIN")
        reader.db.execute("SELECT count(*) FROM sources").fetchone()
        pauses = []

        def leave(seconds):
            pauses.append(seconds)
            reader.db.rollback()

        with patch.object(core.time, "sleep", leave), patch.object(core, "SHRINK_HOLD", 0.01):
            self.assertEqual(self.store.checkpoint(limit=0)["bytes"], 0)
        self.assertEqual(pauses, [core.SHRINK_PAUSE])
        self.assertEqual(self.store.db.execute("PRAGMA busy_timeout").fetchone()[0], 0)

    def test_round_robin_and_lease_takeover(self):
        from types import SimpleNamespace
        from aos.host.duties import Duties

        host = SimpleNamespace(
            store=self.store,
            policy=replace(POLICY, lease=2),
            providers={
                "fake-github": Fake(self.root),
                "slack": Fake(self.root, "slack", "chat"),
            },
            writer=SimpleNamespace(cap=1 << 24),
            layers={
                "machine": {
                    "counter_ms": 25,
                    "poll_seconds": 0.01,
                    "checkpoint_seconds": 30,
                }
            },
        )
        self.db.executescript(
            "INSERT INTO sources VALUES('hot',0,0,0),('stalled',0,0,0),('other',0,0,0)"
        )

        host.providers["slack"].control.write_text("stall")
        duties = Duties(
            host,
            {"hot": "fake-github", "stalled": "slack", "other": "fake-github"},
        )

        os.utime(self.store.path, (0, 0))  # The last checkpoint is long ago.

        def reached(source):
            return (
                self.db.execute(
                    "SELECT cursor FROM sources WHERE id=?", (source,)
                ).fetchone()[0]
                > 0
            )

        def drive_until(predicate):
            duties.listen("a", 0, time.monotonic() + 15, cancel=predicate)
            self.assertTrue(predicate())

        try:
            drive_until(
                lambda: (
                    reached("other")
                    and bool(
                        self.db.execute(
                            "SELECT 1 FROM leases WHERE kind='checkpoint'"
                        ).fetchone()
                    )
                    and bool(
                        self.db.execute(
                            "SELECT 1 FROM leases WHERE key='stalled'"
                        ).fetchone()
                    )
                )
            )
            host.providers["slack"].control.write_text("online")
            drive_until(lambda: reached("stalled"))
        finally:
            for worker, _ in duties.active.values():
                worker.kill()
                worker.wait(timeout=5)


class FrozenIntents(Case):
    def test_original_bytes_survive_revision_and_repair(self):
        retry_fixture_writes(self.store)
        fake = Fake(self.root)
        fake.control.write_text("down")
        providers = {"fake-github": fake}
        receipt = delivery.send(
            self.store,
            providers,
            DEST,
            policy=POLICY,
            body=b"old",
            attachments=(b"file",),
            launch=False,
        )
        self.send(receipt["subject"], 1, b"new")
        content.collect(self.store, 0)
        fake.control.write_text("online")
        attempt = settle(self.store, providers, POLICY, receipt["operation"])
        self.assertEqual(attempt.status, "confirmed")
        with closing(sqlite3.connect(fake.path)) as db:
            self.assertEqual(
                db.execute("SELECT payload FROM posts").fetchone()[0], b"oldfile"
            )
            db.execute("UPDATE posts SET payload=x'00'")
            db.commit()
        self.assertEqual(fake.inspect(attempt).status, "uncertain")
        self.assertFalse(self.db.execute("SELECT 1 FROM sync_files").fetchone())

    def test_out_of_order_echo(self):
        fake = Fake(self.root)
        fake.control.write_text("lost")
        receipt = delivery.send(
            self.store,
            {"fake-github": fake},
            DEST,
            policy=POLICY,
            body=b"first",
            launch=False,
        )
        attempt = sync.latest(self.db, receipt["operation"])
        echo = fake.inspect(attempt)
        self.store.write(
            lambda tx: sync.record(tx, attempt, echo, POLICY, inspect=True)
        )
        self.assertEqual(sync.latest(self.db, attempt.operation).status, "confirmed")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 1
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM evidence").fetchone()[0], 2
        )

    def test_native_passthrough_with_broken_home(self):
        executable = self.root / "git"
        executable.write_text('#!/bin/sh\ncat\nprintf "%s\\n" "$@" >&2\nexit 42\n')
        executable.chmod(0o700)
        env = dict(
            os.environ,
            PATH=str(self.root) + ":" + os.environ["PATH"],
            AIRSTACK_AOS_HOME="/missing",
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "aos.entry",
                "git",
                "--operator",
                "--override",
                "a b",
            ],
            input=b"raw",
            capture_output=True,
            env=env,
        )
        self.assertEqual(
            (proc.returncode, proc.stdout, proc.stderr),
            (42, b"raw", b"--operator\n--override\na b\n"),
        )

    def test_foreground_lost_reply_is_inspection_only(self):
        fake = Fake(self.root)
        providers = {"fake-github": fake}
        fake.control.write_text("lost")
        action = replace(DEST, action="merge", precondition="fixed-head")
        with self.assertRaisesRegex(Failure, "UNCERTAIN") as failed:
            delivery.send(self.store, providers, action, foreground=True, policy=POLICY)
        op = failed.exception.details["operation"]
        fake.control.write_text("online")
        delivery.drain(self.store, providers, POLICY)
        attempt = sync.latest(self.db, op)
        self.assertEqual(attempt.status, "uncertain")
        self.assertFalse(self.db.execute("SELECT 1 FROM outbox").fetchone())
        outcome = fake.inspect(attempt)
        self.store.write(
            lambda tx: sync.record(tx, attempt, outcome, POLICY, inspect=True)
        )
        self.assertEqual(sync.latest(self.db, op).status, "confirmed")
        with closing(sqlite3.connect(fake.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 1)

    def test_stalling_transport_and_independent_claim(self):
        fake = Fake(self.root)
        fake.control.write_text("stall")
        policy = replace(POLICY, request=0.25)
        deadline = time.monotonic() + policy.request + 5
        receipt = delivery.send(
            self.store,
            {"fake-github": fake},
            DEST,
            body=b"work",
            deadline=deadline,
            policy=policy,
            launch=False,
        )
        self.assertLess(time.monotonic(), deadline)
        self.assertEqual(receipt["status"], "uncertain")
        self.db.execute("INSERT INTO assignments(id,status) VALUES('other','pending')")
        self.store.write(lambda tx: seats.claim(tx, "a", "other"))
        self.assertEqual(
            self.db.execute("SELECT claimant FROM assignments").fetchone()[0], "a"
        )
        fake.control.write_text("online")
        delivery.drain(self.store, {"fake-github": fake}, POLICY)
        self.assertEqual(sync.latest(self.db, receipt["operation"]).status, "confirmed")


class ReviewCases(Case):
    def test_open_without_waiter(self):
        from aos.host.wait import open_work

        result = self.send()
        self.assertEqual(
            open_work(self.store, "a", listening=False), "open work, no waiter"
        )
        self.store.write(lambda tx: router.ack(tx, "a", result["subject"], 1))
        self.assertEqual(open_work(self.store, "a", listening=False), "quiet")
        self.assertEqual(
            open_work(self.store, "b", listening=False), "open work, no waiter"
        )

    def test_enqueue_while_releasing_idle_lease(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        holder = claims.identity()
        lease = self.store.write(
            lambda tx: claims.acquire(tx, "sync", "p7", holder, 15)
        )
        self.assertIsNone(
            self.store.write(lambda tx: claims.acquire(tx, "sync", "p7", "other", 2))
        )
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM leases WHERE kind='sync' AND until>?",
                (time.monotonic(),),
            ).fetchone()[0],
            1,
        )
        ready, go, attempting = Event(), Event(), Event()

        def enqueue():
            with closing(Store(self.root, "p7")) as other:
                other.routing = self.store.routing
                other.db.set_trace_callback(
                    lambda sql: attempting.set() if sql == "BEGIN IMMEDIATE" else None
                )
                ready.set()
                self.assertTrue(go.wait(10))
                # Queue a message whose provider will be available at helper startup.
                delivery.send(other, {}, DEST, policy=POLICY, launch=False)
                return delivery.ensure(
                    other,
                    {"fake-github": Fake(self.root)},
                    POLICY,
                )

        # Stage the contention before the 10 ms handler clock starts.
        original = self.store._begin

        def begin(deadline):
            first, _, retries = original(deadline)
            go.set()
            self.assertTrue(attempting.wait(5))
            return first, time.monotonic(), retries

        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(enqueue)
            self.assertTrue(ready.wait(5))
            with patch.object(self.store, "_begin", side_effect=begin):
                self.assertTrue(
                    self.store.write(lambda tx: delivery.release_if_idle(tx, lease))
                )
            child = worker.result(timeout=10)
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertEqual(
            self.db.execute("SELECT status FROM outbox").fetchone()[0], "confirmed"
        )

    def test_transient_lease_and_drain_failures(self):
        delivery.send(self.store, {}, DEST, launch=False)
        original = self.store.write
        # Fail acquisition, then fail work after acquisition succeeds.
        errors = iter(["STATE_BUSY", "BUDGET", "STORAGE", None, "STATE_BUSY"])

        def flaky(*args, **kwargs):
            code = next(errors, None)
            if code:
                raise Failure(code)
            return original(*args, **kwargs)

        with patch.object(self.store, "write", flaky):
            delivery.drain(self.store, {"fake-github": Fake(self.root)}, POLICY)
        self.assertEqual(
            self.db.execute("SELECT status FROM outbox").fetchone()[0], "confirmed"
        )

    def test_budget_retry_and_rollback_timings(self):
        attempts = []
        spans = []
        self.store.timing = lambda *args: spans.append(args)

        def apply(tx):
            attempts.append(tx.call)
            tx.db.execute("INSERT INTO assignments(id,status) VALUES('work','pending')")
            seats.claim(tx, "a", "work")
            if len(attempts) == 1:
                raise Failure("BUDGET")

        with patch("aos.core.store.now", return_value=time.monotonic()):
            self.store.write(apply)
        self.assertEqual(attempts, [attempts[0]] * 2)
        self.assertEqual([span[-1] for span in spans], ["BUDGET", "committed"])
        self.assertEqual(self.db.execute("SELECT seq FROM project").fetchone()[0], 1)

    def test_time_limits_retry_and_size_limits_do_not(self):
        for details, tries in ((dict(elapsed=1), limits.TRIES), (dict(bound=256), 1)):
            calls = []

            def apply(tx):
                calls.append(tx.call)
                raise Failure("BUDGET", **details)

            with self.subTest(details), self.assertRaisesRegex(Failure, "BUDGET"):
                Store.write(self.store, apply)
            self.assertEqual(len(calls), tries)

    def test_error_after_a_saved_step_does_not_advise_a_repeat(self):
        def fail(tx):
            raise Failure("BUDGET", elapsed=1, next="The database did not change. Run the command again")

        for step, text in ((None, "did not change"), (lambda tx: tx.event("test", "pr:1"), "earlier step")):
            with self.subTest(text):
                if step:
                    Store.write(self.store, step)
                with self.assertRaises(Failure) as raised:
                    Store.write(self.store, fail)
                self.assertIn(text, raised.exception.details["next"])

    def test_paused_writer_commits_within_the_elapsed_limit(self):
        def apply(tx):
            calls.append(tx.call)
            time.sleep(pause)
            tx.db.execute("INSERT INTO topics(id) VALUES(?)", (f"issue:{pause}{len(calls)}",))

        calls, pause = [], 0.03
        with patch.object(limits, "HOLD_SECONDS", 5):
            Store.write(self.store, apply)
        self.assertEqual(len(calls), 1)
        calls, pause = [], 0.02
        with patch.object(limits, "HOLD_SECONDS", 0.01), self.assertRaises(Failure) as raised:
            Store.write(self.store, apply)
        self.assertEqual(len(calls), limits.TRIES)
        self.assertIn("paused it for more than 10 ms", raised.exception.details["message"])
        self.assertIn("did not change", raised.exception.details["next"])
        saved = self.db.execute("SELECT count(*) FROM topics WHERE id LIKE 'issue:%'")
        self.assertEqual(saved.fetchone()[0], 1)

    def test_publication_unlocked_before_dispatch(self):
        original = delivery.deliver

        def inspect(store, attempt, *args, **kwargs):
            subject = json.loads(attempt.intent)["subject"]
            with content.lock(store.root, subject + ".r1", False):
                return original(store, attempt, *args, **kwargs)

        with patch.object(delivery, "deliver", inspect):
            receipt = delivery.send(self.store, {"fake-github": Fake(self.root)}, DEST)
        self.assertEqual(receipt["status"], "confirmed")

    def test_contradiction_and_boot_change(self):
        fake = Fake(self.root)
        fake.control.write_text("down")
        receipt = delivery.send(self.store, {"fake-github": fake}, DEST, launch=False)
        attempt = sync.latest(self.db, receipt["operation"])
        self.assertTrue(sync.expired(replace(attempt, boot="new-boot")))
        from aos.sdk import Outcome

        self.store.write(
            lambda tx: sync.record(
                tx, attempt, Outcome("confirmed", "remote"), POLICY, inspect=True
            )
        )
        self.assertEqual(
            tuple(
                self.db.execute("SELECT status,quarantine,stop FROM outbox").fetchone()
            ),
            ("confirmed", 1, "contradictory success"),
        )


class EvidenceBudget(Case):
    def test_exhausted_budget_attempts_and_result_floor(self):
        with self.store.command():
            self.store.remaining_wait = 0
            with self.assertRaisesRegex(Failure, "BUDGET"):
                self.store.write(lambda tx: None, deadline=0)
        waits = []
        begin = self.store._begin

        def capture(deadline):
            waits.append(self.store.remaining_wait)
            return begin(deadline)

        def exhaust(tx):
            self.store.remaining_wait = 0

        with (
            patch.object(self.store, "_begin", capture),
            patch("aos.core.store.now", return_value=time.monotonic()),
        ):
            result = delivery.send(
                self.store,
                {"fake-github": Fake(self.root)},
                DEST,
                handler=exhaust,
                launch=False,
            )
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(waits, [limits.WAIT_SECONDS, 0.25])

    def test_missing_payload_stops_before_attempt(self):
        fake = Fake(self.root)
        receipt = delivery.send(self.store, {}, DEST, launch=False, body=b"mail")
        (self.root / self.db.execute("SELECT name FROM files").fetchone()[0]).unlink()
        delivery.drain(self.store, {"fake-github": fake}, POLICY)
        self.assertIsNone(sync.latest(self.db, receipt["operation"]))
        self.assertEqual(
            self.db.execute("SELECT stop FROM outbox").fetchone()[0],
            "payload unavailable",
        )
        with patch.object(content, "verify", side_effect=OSError):
            result = delivery.send(
                self.store, {"fake-github": fake}, DEST, launch=False
            )
        self.assertIsNone(sync.latest(self.db, result["operation"]))
        self.assertEqual(result["status"], "stuck")
        self.assertFalse(fake.path.exists())

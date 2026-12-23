import os
import signal
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

from aos.adapters.fake import Fake
from aos.core import backup, sync
from aos.core.store import Failure, Store
from aos.host import poll
from aos.host.sync import drain, ensure, send
from aos.observe import reader
from aos.observe import store as history
from aos.sdk import Destination, Outcome
from tests.base import Case


class History(Case):
    def test_gap_queries_loss_and_conflict(self):
        events = []

        class Capture:
            def offer(self, batch):
                events.extend(batch)

        self.store.history = Capture()
        self.send()
        history.record(self.root, events[1:])
        self.assertEqual(reader.status(self.store)["gaps"], [(1, 1)])
        history.record(self.root, events)
        self.assertFalse(reader.status(self.store)["gaps"])
        self.assertEqual(
            len(
                reader.page(self.root, seat="b", topic="pr:1", call=events[0]["call"])[
                    "events"
                ]
            ),
            1,
        )
        history.record(self.root, [dict(events[0], rev=7)])
        history.record(self.root, events, 0)
        self.assertEqual(
            reader.status(self.store)["losses"], dict(IntegrityError=1, quota=3)
        )
        with self.assertRaises(ZeroDivisionError):
            self.store.write(lambda tx: (tx.event("test", "x"), 1 / 0))
        self.assertEqual(len(events), 3)

    def test_history_sidecars_checked_under_allocation_lock(self):
        import fcntl

        event = self.store.write(lambda tx: tx.event("test", "a"))
        original = history.database

        def inspect(path, table):
            with (path.parent / "allocation").open("ab") as guard:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            original(path, table)

        with patch.object(history, "database", inspect):
            history.record(self.root, [event])
        self.assertEqual(reader.page(self.root)["events"], [event])
        self.assertIsNone(event["execution"])

    def test_history_waits_for_a_busy_lock(self):
        import fcntl
        import threading

        event = self.store.write(lambda tx: tx.event("test", "a"))
        (self.root / "events").mkdir(mode=0o700, exist_ok=True)
        with history.allocation(self.root / "events") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            timer = threading.Timer(0.1, fcntl.flock, (guard, fcntl.LOCK_UN))
            timer.start()
            history.record(self.root, [event], wait=history.WAIT_SECONDS)
            timer.join()
            self.assertEqual(reader.page(self.root)["events"], [event])
            status = reader.status(self.store)
            self.assertEqual((status["losses"], status["recent"]), ({}, False))
            fcntl.flock(guard, fcntl.LOCK_EX)
            start = time.monotonic()
            history.record(self.root, [event, event])
            history.record(self.root, [])
            self.assertLess(time.monotonic() - start, 1)
        status = reader.status(self.store)
        self.assertEqual((status["losses"], status["recent"]), ({"lock_busy": 2}, True))

    def test_old_losses_and_gaps_are_not_recent(self):
        events = []
        with patch.object(self.store, "history", type("Capture", (), {"offer": lambda _, batch: events.extend(batch)})()):
            for _ in range(3):
                self.store.write(lambda tx: tx.event("test", "a"))
        old = time.time() - 2 * 86400
        history.record(self.root, [dict(events[0], recorded_at=old), dict(events[2], recorded_at=old)])
        losses = self.root / "events/losses"
        losses.write_text(f"1 quota {old}\n")
        status = reader.status(self.store)
        self.assertEqual((status["gaps"], status["losses"], status["recent"]), ([(2, 2)], {"quota": 1}, False))
        losses.write_text(f"1 quota bad\nx\n2 lock_busy {time.time()}\n")
        status = reader.status(self.store)
        self.assertEqual((status["losses"], status["recent"]), ({"lock_busy": 2}, True))

    def test_frozen(self):
        writer = history.Writer(self.root)
        self.store.history = writer
        self.send()
        os.kill(writer.worker.pid, signal.SIGSTOP)
        try:
            self.send()
            writer.close()
            self.assertIsNone(writer.worker.poll())
        finally:
            os.kill(writer.worker.pid, signal.SIGCONT)
            writer.worker.wait(timeout=3)
        self.assertEqual(len(reader.page(self.root)["events"]), 6)


class Delivery(Case):
    def setUp(self):
        super().setUp()
        self.fake = Fake(self.root)
        self.providers = {"fake-github": self.fake}
        self.dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        self.policy = sync.Policy(backoff=0.03, lease=5, request=3, retries=4)

    def post(self, mode="online", dest=None, **kw):
        self.fake.control.write_text(mode)
        return send(
            self.store,
            self.providers,
            dest or self.dest,
            policy=self.policy,
            launch=False,
            body=b"original",
            **kw,
        )

    def count(self):
        with closing(sqlite3.connect(self.fake.path)) as db:
            return db.execute("SELECT count(*) FROM posts").fetchone()[0]

    def test_origin_and_contradictions(self):
        receipt = self.post()
        self.assertEqual(receipt["status"], "confirmed")
        attempt = sync.latest(self.db, receipt["operation"])
        for state in ("rejected", "uncertain"):
            self.store.write(
                lambda tx: sync.record(
                    tx, replace(attempt, status="started"), Outcome(state), self.policy
                )
            )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM evidence").fetchone()[0], 3
        )
        self.assertEqual(sync.latest(self.db, receipt["operation"]).status, "confirmed")
        self.assertEqual(self.count(), 1)

    def test_lost_reply(self):
        receipt = self.post("lost")
        self.assertEqual(receipt["status"], "uncertain")
        drain(self.store, self.providers, self.policy)
        self.assertEqual(sync.latest(self.db, receipt["operation"]).status, "confirmed")
        self.assertEqual(self.count(), 1)

    def test_last_call(self):
        for kind in ("pr.comment", "issue.comment", "chat.post"):
            self.post("down", replace(self.dest, action=kind))
        # Give the last helper a stable remote and make all three rows due.
        self.fake.control.write_text("online")
        self.db.execute("UPDATE outbox SET due=0")
        helper = ensure(self.store, self.providers, self.policy)
        self.assertEqual(helper.wait(timeout=15), 0)
        self.assertEqual(self.count(), 3)
        self.assertIsNone(sync.next_item(self.db))

    def test_no_action_backlog(self):
        for action in ("merge", "issue.close"):
            dest = replace(self.dest, action=action)
            with self.assertRaisesRegex(Failure, "UNAVAILABLE"):
                self.post("down", dest, foreground=True)
            with self.assertRaises(ValueError):
                self.post(dest=dest)
        self.assertFalse(self.db.execute("SELECT * FROM outbox").fetchall())
        drain(self.store, self.providers, self.policy)
        self.assertFalse(self.fake.path.exists())

    def test_stuck_and_restore(self):
        self.post("down")
        bundle, destination = self.root.parent / "bundle", self.root.parent / "restore"
        backup.snapshot(self.store, bundle)
        self.fake.control.write_text("online")
        drain(self.store, self.providers, self.policy)
        backup.restore(bundle, destination, "p7")
        with closing(Store(destination, "p7")) as store:
            self.assertIsNone(sync.next_item(store.db))
            self.assertEqual(store.identity[-1], 1)
            backup.reconcile(store, self.providers, self.policy, ledger=self.store)
            self.assertEqual(
                store.db.execute("SELECT status FROM outbox").fetchone()[0], "confirmed"
            )
            drain(store, self.providers, self.policy)
        self.assertEqual(self.count(), 1)
        self.post("down")
        drain(self.store, {}, replace(self.policy, retries=2))
        self.assertIn(
            "missing dependency",
            self.db.execute(
                "SELECT stop FROM outbox WHERE stop IS NOT NULL"
            ).fetchone()[0],
        )
        self.assertIsNone(ensure(self.store, self.providers, self.policy))

    def test_restore_requires_settled_absence(self):
        receipt = self.post("down")
        bundle, destination = self.root.parent / "bundle", self.root.parent / "restore"
        backup.snapshot(self.store, bundle)
        backup.restore(bundle, destination, "p7")
        with closing(Store(destination, "p7")) as store:
            self.fake.control.write_text("partial")
            backup.reconcile(store, self.providers, self.policy, ledger=self.store)
            self.assertIsNone(sync.next_item(store.db))
            self.assertFalse(self.fake.path.exists())
            self.fake.control.write_text("online")
            backup.reconcile(store, self.providers, self.policy, ledger=self.store)
            self.assertEqual(sync.next_item(store.db)["id"], receipt["operation"])
            drain(store, self.providers, self.policy)
            self.assertIsNone(sync.next_item(store.db))
        self.assertEqual(self.count(), 1)

    def test_poll_fencing_and_overlap(self):
        self.db.executescript("INSERT INTO sources VALUES('one',0,0,0),('two',0,0,0)")
        clock = self.enterContext(patch("aos.core.claims.time"))
        clock.monotonic.return_value = 100
        old = poll.claim(self.store, "one", 1)
        self.assertIsNone(poll.claim(self.store, "one", 1))
        clock.monotonic.return_value += 2
        page = [
            dict(
                provider="fake-github",
                host="local",
                resource="pr:1",
                object="comment:1",
                version="1",
            )
        ]
        for name in ("one", "two"):
            poll.apply(self.store, *poll.claim(self.store, name, 2), page)
        with self.assertRaisesRegex(Failure, "FENCED"):
            poll.apply(self.store, *old, page)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM observations").fetchone()[0], 1
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM obligations").fetchone()[0], 2
        )
        with self.assertRaisesRegex(Failure, "CONFLICT"):
            poll.apply(
                self.store,
                *poll.claim(self.store, "one", 2),
                [dict(page[0], deleted=True)],
                complete=False,
            )

    def test_restore_continues_after_one_failed_item(self):
        self.post("down")
        self.post("down")
        bundle, destination = self.root.parent / "bundle", self.root.parent / "restore"
        backup.snapshot(self.store, bundle)
        self.fake.control.write_text("online")
        drain(self.store, self.providers, self.policy)
        backup.restore(bundle, destination, "p7")
        with closing(Store(destination, "p7")) as target:
            write = target.write
            calls = []

            def fail_first(fn):
                calls.append(fn)
                if len(calls) == 1:
                    raise Failure("STATE_BUSY")
                return write(fn)

            with patch.object(target, "write", fail_first):
                backup.reconcile(target, self.providers, self.policy, ledger=self.store)
            self.assertEqual(
                target.db.execute("SELECT sum(quarantine) FROM outbox").fetchone()[0], 1
            )
            backup.reconcile(target, self.providers, self.policy, ledger=self.store)
            self.assertEqual(
                target.db.execute("SELECT sum(quarantine) FROM outbox").fetchone()[0], 0
            )
        self.assertEqual(self.count(), 2)

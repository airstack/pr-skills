"""Advance a single clock at a time, independent of SQLite wall time."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
from threading import Barrier
import time
from unittest.mock import patch

from aos.core import backup, claims, content, mail, retention, sync, views
from aos.core.store import Failure, Store
from aos.host import config
from aos.host.sync import send
from aos.adapters.fake import Fake
from aos.observe import reader, store as history
from aos.sdk import Destination
from tests.base import Case

DAY = 86400


class Retention(Case):
    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()[0]

    def publish(self, kind="send"):
        now = time.time()
        with content.publish(self.store, "work", 0, b"text", (b"image",)) as files:
            self.store.write(
                lambda tx: mail.publish(
                    tx,
                    mail.Post(
                        "pr:1", "title", kind, (), "main", "", "local", now + 30 * DAY
                    ),
                    "work",
                    files,
                ),
                actor="origin",
            )
        return "m" + str(self.one("SELECT number FROM messages"))

    def prune(self, **changes):
        settings = dict(config.MACHINE, **changes)
        now = time.time() + 2 * DAY
        for clock, limit in retention.batches(settings, now):
            retention.batch(self.store, lambda: None, clock, now, limit)

    def test_body_attachment_and_closure_proof(self):
        number = self.publish()
        for seat in ("a", "b"):
            self.store.write(lambda tx: mail.ack(tx, [number]), actor=seat)
            if seat == "a":
                self.prune(acked_days=1)
                self.assertIsNone(
                    self.one("SELECT retired FROM files WHERE kind='body'")
                )
        proof = self.one("SELECT acknowledged FROM obligations WHERE seat='a'")
        self.prune(attachment_days=1)
        self.assertEqual(
            self.one("SELECT kind FROM files WHERE retired IS NOT NULL"), "attachment"
        )
        self.assertTrue(self.one("SELECT count(*) FROM obligation_reasons"))
        self.prune(closed_days=1)
        self.assertEqual(self.one("SELECT count(*) FROM obligation_reasons"), 0)
        self.assertEqual(
            self.one("SELECT acknowledged FROM obligations WHERE seat='a'"), proof
        )
        self.prune(acked_days=1)
        page = views.read(self.db, "a", number, None, 100, "main")
        self.assertEqual(self.one("SELECT title FROM mail"), "title")
        self.assertIn("body pruned", page.render(self.store))
        self.assertIn("origin", page.render(self.store))
        with (
            patch("pathlib.Path.unlink", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            content.collect(self.store, grace=0)
        content.collect(self.store, grace=0)
        self.assertFalse((self.root / "messages/bodies/work.r1").exists())

    def test_single_winner_and_broken_history(self):
        number = self.publish()
        gate = Barrier(2)

        def race(expire):
            with closing(Store(self.root, "p7")) as db:
                gate.wait()

                def close(tx):
                    if expire:
                        mail.expire(tx, time.time() + 31 * DAY)
                    else:
                        mail.ack(tx, [number])
                    return tx.events

                return db.write(close, actor="a")

        with ThreadPoolExecutor(2) as workers:
            first, second = workers.map(race, (True, False))
        events = first + second
        closures = [
            e
            for e in events
            if e["seat_id"] == "a" and (e["cause"] or e["type"] == "inbox.acked")
        ]
        self.assertEqual(len(closures), 1)
        self.assertEqual(
            self.one("SELECT count(*) FROM obligations WHERE closed IS NULL"), 0
        )
        self.assertFalse(
            self.store.write(
                lambda tx: (mail.expire(tx, time.time() + 32 * DAY), tx.events)[1]
            )
        )
        self.assertEqual(self.one("SELECT count(*) FROM messages"), 1)

    def test_independent_expiry_and_resume(self):
        self.store.routing.obligation_days = 1
        self.db.execute("UPDATE seats SET alias='@owner-1' WHERE id='a'")
        self.db.execute(
            "INSERT INTO assignments(id,role,claimant,status) VALUES('a1','owner','a','claimed')"
        )
        self.db.execute("INSERT INTO assignment_scopes VALUES('a1','pr:1')")
        number = self.publish("ask")
        self.store.write(lambda tx: mail.ack(tx, [number]), actor="a")
        self.assertIn("reply required", views.compact(self.db, "a").render(self.store))
        later = time.time() + 2 * DAY
        self.assertNotIn(
            "reply required", views.compact(self.db, "a", now=later).render(self.store)
        )
        counter = self.one("SELECT sum(counter) FROM seats")
        self.store.history = type("Broken", (), {"offer": lambda *_: 1 / 0})()
        self.store.write(lambda tx: mail.expire(tx, later))
        self.assertTrue(self.one("SELECT acknowledged FROM obligations WHERE seat='a'"))
        self.assertEqual(self.one("SELECT expired FROM mail"), 0)
        self.assertEqual(
            self.one("SELECT closed FROM obligations WHERE seat='a'"), "expired"
        )
        self.assertEqual(counter, self.one("SELECT sum(counter) FROM seats"))
        self.assertEqual(self.one("SELECT count(*) FROM messages"), 1)

    def test_message_expiry_events_and_no_stale_mirror(self):
        number = self.publish()
        self.db.execute("UPDATE mail SET expires=0")
        file = self.one("SELECT body FROM revisions")
        self.db.execute("""INSERT INTO outbox(id,subject,rev,destination,kind,purpose,intent,status,expires,due)
             VALUES('op','work',1,'dest','pr.comment','mirror','{}','queued',0,0)""")
        self.db.execute("INSERT INTO sync_files VALUES('op',?)", (file,))

        def expire(tx):
            mail.expire(tx, time.time())
            return tx.events

        events = self.store.write(expire)
        self.assertEqual([e["type"] for e in events], ["expired"] * 3)
        self.assertFalse(self.store.write(expire))
        history.record(self.root, events)
        self.assertEqual(len(reader.page(self.root, type="expired")["events"]), 3)
        self.assertEqual(self.one("SELECT stop FROM outbox"), "expired")
        self.assertIsNone(sync.next_item(self.db))
        self.assertNotIn(number, views.compact(self.db, "a").render(self.store))
        self.prune()
        self.assertEqual(self.one("SELECT count(*) FROM sync_files"), 0)

    def test_operator_resolution_and_pins(self):
        dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        receipt = send(
            self.store, {}, dest, body=b"held", attachments=(b"held",), launch=False
        )
        op = receipt["operation"]
        self.db.execute("UPDATE outbox SET quarantine=1")
        self.prune(attachment_days=1)
        self.assertIsNone(self.one("SELECT retired FROM files WHERE kind='attachment'"))

        def resolve(tx):
            sync.resolve(tx, "a", op)
            return tx.events

        self.assertEqual(self.store.write(resolve)[0]["type"], "sync.resolved")
        self.assertIsNone(sync.next_item(self.db))
        self.assertIsNone(sync.latest(self.db, op))
        with self.assertRaises(Failure):
            self.store.write(resolve)
        self.prune(attachment_days=1)
        self.assertIsNone(self.one("SELECT retired FROM files WHERE kind='attachment'"))
        self.db.execute("UPDATE obligations SET closed='ack'")
        self.prune(attachment_days=1)
        self.assertTrue(self.one("SELECT retired FROM files WHERE kind='attachment'"))

    def test_attempt_and_delivery_clocks(self):
        dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        provider = Fake(self.root)
        receipt = send(
            self.store, {"fake-github": provider}, dest, body=b"text", launch=False
        )
        self.assertEqual(receipt["status"], "confirmed")
        self.prune(sync_days=1)
        self.assertNotIn("files", json.loads(self.one("SELECT intent FROM outbox")))
        self.assertIn("files", json.loads(self.one("SELECT intent FROM attempts")))
        self.prune(attempt_days=1)
        self.assertNotIn("files", json.loads(self.one("SELECT intent FROM attempts")))
        self.assertTrue(self.one("SELECT proof FROM evidence"))
        self.assertTrue(self.one("SELECT remote_id FROM mirrors"))

    def test_retire_only_proven_gone_and_keep_fences(self):
        self.store.machine_id = "dev"
        self.db.execute("UPDATE seats SET last_seen=0")
        self.db.execute(
            "INSERT INTO assignments(id,claimant,status) VALUES('claim','a','claimed')"
        )
        self.db.execute("INSERT INTO executions VALUES(1,'a',1,'key','old',0,NULL)")
        self.db.execute(
            "INSERT INTO executions VALUES(2,'a',2,?,'new',0,NULL)",
            (json.dumps(["dev", claims.identity()]),),
        )
        self.db.execute("UPDATE seats SET execution=2 WHERE id='a'")
        self.db.execute(
            "INSERT INTO observations(provider,host,resource,object,version,subject,event) VALUES('f','h','r','o','v','s','e')"
        )
        self.prune(fence_days=99999, observation_days=1)
        self.assertIsNone(self.one("SELECT event FROM observations"))
        self.assertEqual(
            tuple(
                self.db.execute("SELECT subject,version FROM observations").fetchone()
            ),
            ("s", "v"),
        )
        self.assertEqual(self.one("SELECT route FROM executions WHERE id=1"), "old")
        self.prune()
        self.assertIsNone(self.one("SELECT route FROM executions WHERE id=1"))
        self.assertEqual(self.one("SELECT instance FROM executions WHERE id=1"), "key")
        self.assertEqual(self.one("SELECT route FROM executions WHERE id=2"), "new")
        # No execution evidence, and a follow is still active.
        self.assertFalse(self.one("SELECT count(*) FROM seats WHERE retired IS NOT NULL"))
        self.db.execute(
            "INSERT INTO executions VALUES(3,'b',1,?,'idle',0,NULL)",
            (json.dumps(["dev", "old/ns/1/1"]),),
        )
        self.db.execute("UPDATE seats SET execution=3 WHERE id='b'")
        self.prune()
        self.assertIsNone(self.one("SELECT retired FROM seats WHERE id='b'"))
        self.db.execute("DELETE FROM subscriptions WHERE seat='b'")
        self.prune()
        self.assertEqual(self.one("SELECT auto_memberships FROM seats WHERE id='b'"), "[]")
        self.assertEqual(self.one("SELECT route FROM executions WHERE id=3"), "idle")

    def test_replace_v1_history_and_prune_by_arrival(self):
        path = self.root / "events/events.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA user_version=1;
                CREATE TABLE store(id TEXT PRIMARY KEY, floor INTEGER);
                INSERT INTO store VALUES('old',0);
                CREATE TABLE events(project TEXT,id TEXT,seq INTEGER,PRIMARY KEY(project,id));
            """)
        path.chmod(0o600)
        events = self.store.write(lambda tx: [tx.event("test", "a"), tx.event("test", "b")])
        events[0]["recorded_at"] -= 2 * DAY
        history.record(self.root, events[::-1])
        self.assertEqual(len(reader.page(self.root)["events"]), 2)
        history.prune(self.root, dict(config.MACHINE, event_days=1), time.time())
        with reader.open_history(self.root) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            generation, floor, arrival = db.execute("SELECT * FROM store").fetchone()
            self.assertNotEqual(generation, "old")
            self.assertEqual((floor, arrival), (1, 2))

    def test_events_and_logs(self):
        events = self.store.write(lambda tx: [tx.event("test", "a")])
        history.record(self.root, events)
        segment = self.root / "logs/1.jsonl"
        segment.write_text("redacted")
        history.prune(
            self.root,
            dict(config.MACHINE, log_days=3, event_days=1),
            time.time() + 2 * DAY,
        )
        self.assertEqual(reader.status(self.store)["floor"], 1)
        self.assertTrue(segment.exists())
        history.prune(self.root, dict(config.MACHINE, log_bytes=1), time.time())
        self.assertFalse(segment.exists())
        self.assertTrue(reader.status(self.store)["log_gap"])

    def test_rotation_and_corrupt_recovery(self):
        self.publish()
        settings = dict(config.MACHINE, backup_copies=2)

        def rotate():
            return backup.rotate(self.store, settings, lambda: None)

        first = rotate()
        with (
            patch("shutil.copy", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            rotate()
        self.assertTrue(first.exists())
        second = rotate()
        latest = rotate()
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        (second / "messages/bodies/work.r1").write_bytes(b"corrupt")
        destination = self.root.parent / "recovered"
        with self.assertRaises(ValueError):
            backup.restore(second, destination, "p7")
        self.assertFalse(destination.exists())
        self.store.close()
        (self.root / "state/state.sqlite").write_bytes(b"corrupt")
        backup.restore(latest, destination, "p7")
        with closing(Store(destination, "p7")) as db:
            self.assertIn("text", views.compact(db.db, "a").render(db))
            self.assertGreater(
                db.db.execute("SELECT next_number FROM project").fetchone()[0], 2
            )
            self.assertFalse((destination / "events/events.sqlite").exists())

    def test_body_search_runs_outside_the_write(self):
        number = self.publish()
        for seat in ("a", "b"):
            self.store.write(lambda tx: mail.ack(tx, [number]), actor=seat)
        clock = retention.Bodies(time.time() + DAY)
        find, writing = clock.find, []

        def spy(db, limit):
            writing.append(db.in_transaction)
            find(db, limit)

        clock.find = spy
        retention.batch(self.store, lambda: None, clock, time.time(), 64)
        self.assertEqual(writing, [False])
        self.assertEqual(self.one("SELECT kind FROM files WHERE retired IS NOT NULL"), "body")

    def test_body_that_reopens_after_the_search_stays(self):
        number = self.publish()
        for seat in ("a", "b"):
            self.store.write(lambda tx: mail.ack(tx, [number]), actor=seat)
        clock = retention.Bodies(time.time() + DAY)
        clock.find(self.db, 64)
        self.assertEqual(len(clock.found), 1)
        self.db.execute("UPDATE obligations SET closed=NULL WHERE seat='a'")
        self.store.write(lambda tx: clock(tx, time.time(), 64))
        self.assertEqual(self.one("SELECT count(*) FROM files WHERE retired IS NOT NULL"), 0)

    def test_race_sweep_holders(self):
        settings = dict(config.MACHINE)
        self.db.execute("UPDATE maintenance SET backed=0")
        gate = Barrier(2)

        def run():
            with closing(Store(self.root, "p7")) as store:
                gate.wait()
                return retention.sweep(store, settings)

        with ThreadPoolExecutor(2) as workers:
            futures = [workers.submit(run) for _ in range(2)]
            self.assertTrue(any([f.result() for f in futures]))
        self.assertEqual(len(list((self.root / "backups").glob("copy-*"))), 1)

    def test_rollback_across_compaction_clocks(self):
        self.publish()
        self.db.execute("UPDATE obligations SET closed='ack'")
        self.db.execute("UPDATE observations SET observed=0")
        self.db.execute(
            "INSERT INTO observations(provider,host,resource,object,version,subject,event,observed) VALUES('f','h','r','o','v','s','e',0)"
        )
        self.db.execute("INSERT INTO executions VALUES(1,'a',1,'key','old',0,NULL)")
        self.db.execute(
            """INSERT INTO attempts(operation,number,status,intent,started,boot,finished) VALUES('op',1,'confirmed','{"params":{}}',0,'old',0)"""
        )

        now = time.time() + 32 * DAY
        for clock, limit in retention.batches(config.MACHINE, now):
            if isinstance(clock, retention.Bodies):
                clock.find(self.db, limit)
                self.assertTrue(clock.found)

            def interrupt(tx):
                clock(tx, now, limit)
                raise RuntimeError("interrupted")

            with self.assertRaises(RuntimeError):
                self.store.write(interrupt)
        self.assertEqual(self.one("SELECT event FROM observations"), "e")
        self.assertTrue(self.one("SELECT count(*) FROM obligation_reasons"))
        self.assertIn("params", self.one("SELECT intent FROM attempts"))
        self.assertTrue(self.one("SELECT route FROM executions"))
        self.assertFalse(
            self.one("SELECT count(*) FROM files WHERE retired IS NOT NULL")
        )

    def test_restart_skips_expired_queue(self):
        from aos.host.sync import drain

        dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        send(self.store, {}, dest, body=b"stale", launch=False)
        self.db.execute("UPDATE outbox SET expires=0")
        provider = Fake(self.root)
        with closing(Store(self.root, "p7")) as next_store:
            drain(next_store, {"fake-github": provider}, sync.Policy())
        self.assertFalse(provider.path.exists())
        self.assertEqual(self.one("SELECT stop FROM outbox"), "expired")

    def test_expiry_fences_delayed_dispatch_and_keeps_live_pins(self):
        dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        now = time.time()
        start = time.monotonic()
        with patch("time.time", return_value=now), patch("time.monotonic", return_value=start):
            receipt = send(
                self.store, {}, dest, body=b"queued", launch=False, expires=now + 1
            )
            op = receipt["operation"]
            intent = self.one("SELECT intent FROM outbox")
            attempt = self.store.write(
                lambda tx: sync.start(
                    tx, op, intent, claims.identity(), start + 60, sync.Policy()
                )
            )
        self.assertLess(attempt.until, start + 2)
        with patch("time.monotonic", return_value=start + 2):
            self.assertTrue(sync.expired(attempt))
        self.db.execute("UPDATE outbox SET stop='expired'")
        self.prune()
        self.assertEqual(self.one("SELECT count(*) FROM sync_files"), 1)
        self.db.execute("UPDATE attempts SET sender='older/namespace/1/1'")
        self.prune()
        self.assertEqual(self.one("SELECT count(*) FROM sync_files"), 0)

    def test_backup_with_continuous_commits_and_rejected_delivery(self):
        import sqlite3
        from threading import Event

        dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        send(self.store, {}, dest, body=b"held", launch=False)
        self.db.execute("UPDATE outbox SET status='rejected'")
        self.db.execute("CREATE TABLE padding AS SELECT zeroblob(8388608) AS data")
        stop, committed = Event(), Event()

        def write():
            with closing(
                sqlite3.connect(self.store.path, isolation_level=None)
            ) as other:
                while not stop.is_set():
                    other.execute("UPDATE seats SET counter=counter+1 WHERE id='a'")
                    committed.set()
                    stop.wait(0.020)

        def check():
            # Require a new commit at the snapshot boundary, even on fast disks.
            committed.clear()
            self.assertTrue(committed.wait(10))

        bundle = self.root.parent / "bundle"
        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(write)
            try:
                self.assertTrue(committed.wait(10))
                backup.snapshot(self.store, bundle, check=check)
                self.assertFalse(worker.done())
            finally:
                stop.set()
                worker.result()
        target = self.root.parent / "restore"
        backup.restore(bundle, target, "p7")
        with closing(Store(target, "p7")) as restored:
            self.assertEqual(
                tuple(
                    restored.db.execute(
                        "SELECT status, quarantine FROM outbox"
                    ).fetchone()
                ),
                ("rejected", 0),
            )

    def test_clock_halves_on_budget_and_commits_independently(self):
        from unittest.mock import Mock
        from aos.host.services import Services
        from aos.plugins.report import render

        self.store.history = Mock()
        self.store.history.offer.side_effect = lambda events: history.record(
            self.root, events
        )
        calls = []

        def clock(tx, now, limit):
            calls.append(limit)
            tx.db.execute("UPDATE seats SET counter=counter+1")
            if limit > 4:
                raise Failure("BUDGET")

        self.db.execute("UPDATE maintenance SET backed=0")

        def failing(tx, now, limit):
            self.assertEqual(self.one("SELECT counter FROM seats WHERE id='a'"), 1)
            tx.db.execute("UPDATE seats SET counter=9")
            raise OSError("clock failed")

        with (
            patch.object(
                retention, "batches", return_value=[(clock, 16), (failing, 64)]
            ),
            patch.object(content, "collect", side_effect=OSError("gc")) as collect,
            patch.object(history, "prune", side_effect=OSError("history")) as prune,
            patch.object(backup, "rotate") as rotate,
            self.assertRaises(ExceptionGroup) as errors,
        ):
            retention.sweep(self.store, config.MACHINE)
        self.assertEqual(len(errors.exception.exceptions), 3)
        events = reader.page(self.root, type="maintenance.failed")["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["data"], {"failure_types": ["STORAGE", "OSError", "OSError"]}
        )
        high = events[0]["seq"]
        services = Services({}, self.store)
        self.assertNotIn("maintenance.failed", render(services, ([], high - 1, 4096)))
        self.assertIn(
            "Recorded maintenance failures · 1", render(services, ([], high, 4096))
        )
        self.assertEqual(sorted(set(calls)), [4, 8, 16])
        self.assertEqual(self.one("SELECT counter FROM seats WHERE id='a'"), 1)
        collect.assert_called_once()
        prune.assert_called_once()
        rotate.assert_called_once()
        self.assertGreater(self.one("SELECT backed FROM maintenance"), 0)

    def test_one_vacuum_after_multiple_batches(self):
        import sqlite3

        event = self.store.write(lambda tx: tx.event("test", "a"))
        history.record(
            self.root, [dict(event, seq=i, id=str(i)) for i in range(1, 601)]
        )
        statements = []
        connect = sqlite3.connect

        def trace(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db

        with patch.object(history.sqlite3, "connect", side_effect=trace):
            history.prune(self.root, dict(config.MACHINE, history_bytes=1), time.time())
        self.assertEqual(reader.status(self.store)["floor"], 600)
        self.assertEqual(statements.count("VACUUM"), 1)
        deletes = [
            i for i, s in enumerate(statements) if s.startswith("DELETE FROM events")
        ]
        self.assertEqual(len(deletes), 3)
        self.assertGreater(statements.index("VACUUM"), deletes[-1])

    def test_delivery_expires_at_earlier_clock(self):
        dest = Destination("fake-github", "account", "pr:1", "pr.comment")
        for opened, delivery, explicit, days in [
            (2, 8, None, 2),
            (8, 3, None, 3),
            (8, 3, 1, 1),
        ]:
            self.store.routing.configure({}, dict(open_days=opened, sync_days=delivery))
            receipt = send(
                self.store,
                {},
                dest,
                body=b"queued",
                launch=False,
                expires=time.time() + explicit * DAY if explicit else None,
            )
            age = self.one(
                "SELECT expires-created FROM outbox WHERE id=?", receipt["operation"]
            )
            self.assertAlmostEqual(age, days * DAY, delta=2)

import os
import time
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from aos.core import content, router, mail
from aos.core.store import Store, Failure
from aos.host.wait import wait
from tests.base import Case


class Core(Case):
    def test_sqlite_uri_delimiters_in_home(self):
        from aos.core.store import create

        root = self.root.parent / "a %3F?#é"
        create(root, "special")
        with closing(Store(root, "special")) as store:
            self.assertEqual(store.identity[0], "special")

    def test_route_once_and_wake(self):
        result = self.send()
        self.assertEqual(result["recipients"], 2)
        self.assertEqual(wait(self.store, "a", 0, 0), 1)
        for _ in range(2):
            self.store.write(lambda tx: router.ack(tx, "a", result["subject"], 1))
        self.db.execute("DELETE FROM subscriptions")
        with closing(Store(self.root, "p7")) as other:
            self.assertEqual(wait(other, "a", 2, time.monotonic() + 0.01), 2)
            self.assertEqual(
                other.db.execute(
                    "SELECT seat FROM obligations WHERE acknowledged IS NULL"
                ).fetchone()[0],
                "b",
            )

    def test_racing_editors(self):
        for i in range(3):
            self.send("m", i)
        gate = Barrier(2)

        def edit(data):
            with closing(Store(self.root, "p7")) as store:
                gate.wait()
                try:
                    self.send("m", 3, data, store)
                    return data
                except Failure as err:
                    self.assertEqual(err.code, "CONFLICT")

        with ThreadPoolExecutor(2) as pool:
            (winner,) = filter(None, pool.map(edit, [b"left", b"right"]))
        self.assertEqual((self.root / "messages/bodies/m.r4").read_bytes(), winner)

    def test_publication_and_orphan(self):
        with content.publish(self.store, "x", 0, b"a") as files:
            content.collect(self.store, 0)
            self.assertTrue((self.root / files[0].name).exists())
        self.send()
        content.collect(self.store, 0)
        self.assertFalse((self.root / files[0].name).exists())
        for row in self.db.execute("SELECT id FROM files"):
            self.assertTrue(content.read(self.store, row[0]))

    def test_budget_and_rollback(self):
        with self.assertRaisesRegex(Failure, "BUDGET"):
            self.store.write(
                lambda tx: tx.db.execute(
                    "WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n) SELECT sum(x) FROM n"
                )
            )
        self.assertFalse(self.db.in_transaction)
        self.db.execute("PRAGMA user_version=100")
        with self.assertRaises(ValueError):
            Store(self.root, "p7")
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], 100)

    def test_old_schema_points_to_fresh_state(self):
        for version in (9, 10, 11, 12):
            with self.subTest(version=version):
                self.db.execute(f"PRAGMA user_version={version}")
                with self.assertRaisesRegex(
                    ValueError,
                    rf"schema {version}.*needs 13.*fresh state.*migrations/v0.10.0/README.md.*9",
                ):
                    Store(self.root, "p7")
                self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], version)

    def test_stopped_writer(self):
        from benchmarks.contention.faults import busy

        result = busy(self.root)
        self.assertEqual((result["code"], result["exit"]), ("STATE_BUSY", 75))
        # Run AOS_PERF=1 python3.15 -m unittest tests.test_core.Core.test_stopped_writer
        if os.getenv("AOS_PERF") == "1":
            self.assertLess(result["return_ms"], 3350)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 0
        )
        self.send()

    def test_current_followers_and_execution_fence(self):
        from aos.host.cli import Snapshot

        with content.publish(self.store, "prepared", 0, b"work") as files:
            with closing(Store(self.root, "p7")) as other:
                other.db.execute("DELETE FROM subscriptions WHERE seat='b'")
                other.db.execute(
                    "INSERT INTO subscriptions(topic,seat,condition,baseline) VALUES('pr:1','b','merged',0)"
                )
                other.db.execute(
                    "UPDATE seats SET generation=2,alias='@seat-1' WHERE id='a'"
                )
            with self.assertRaisesRegex(Failure, "FENCED"):
                self.store.write(lambda tx: Snapshot(tx.db).expect("a", 1))
            result = self.store.write(
                lambda tx: router.message(
                    tx,
                    "prepared",
                    0,
                    "pr:1",
                    files,
                    mail.fixture_post("pr:1", "ask", ("@seat-1",)),
                )
            )
        self.assertEqual(result["recipients"], 2)
        self.db.execute("DELETE FROM subscriptions")
        routes = dict(
            self.db.execute(
                "SELECT seat,group_concat(reason||closure) FROM obligations JOIN obligation_reasons USING(event) GROUP BY seat"
            )
        )
        self.assertIn("follow", routes["b"])
        self.assertNotIn("review", routes["b"])
        self.assertIn("reply", routes["a"])
        self.assertIn("ack", routes["a"])
        self.assertTrue(self.send()["gap"])

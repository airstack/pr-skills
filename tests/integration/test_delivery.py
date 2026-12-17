import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from aos.core.store import Store
from aos.plugins import decode
from aos.plugins.capture.reader import project, records
from tests.fixtures import SAMPLE


class Projection(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.rows = list(records(SAMPLE))

    def test_restart_redelivery_and_history_loss(self):
        with closing(Store(self.root, decode, history=True)) as first:
            self.assertEqual(project(self.rows, first), {"created": 3, "retry": 1})
            delivery = first.wait("pr/7")
        (self.root / "events.sqlite").unlink()
        with closing(Store(self.root, decode)) as second:
            self.assertEqual(second.wait("pr/7"), delivery)
            self.assertEqual(
                second.ack("lane/aaaaaaaaaaaaaaaa", delivery.id), "unchanged"
            )
            self.assertEqual(second.ack("pr/7", delivery.id), "acked")
            self.assertEqual(second.ack("pr/7", delivery.id), "unchanged")
            self.assertEqual(project(self.rows, second)["duplicate"], 3)
            self.assertIsNone(second.wait("pr/7"))
            self.assertEqual(second.counts(), {"lane": 2})
            self.assertFalse((self.root / "events.sqlite").exists())

    def test_failed_wake_insert_rolls_back_fact(self):
        with closing(Store(self.root, decode)) as store:
            store.db.execute("""CREATE TEMP TRIGGER stop BEFORE INSERT ON pending
                BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                project(self.rows, store)
            store.db.execute("DROP TRIGGER stop")
            self.assertEqual(project(self.rows, store)["created"], 3)

    def test_unavailable_diagnostics_do_not_block(self):
        (self.root / "events.sqlite").mkdir()
        with closing(Store(self.root, decode, history=True)) as store:
            project(self.rows, store)
            self.assertEqual(store.history.dropped, 3)
            self.assertEqual(store.counts(), {"lane": 2, "pr": 1})

    def test_conflicting_lane_withdraws_delivery_even_after_retry(self):
        directive = next(row for row in self.rows if row.get("action") == "directive")
        alternate = dict(directive, target_lane="0" * 16)
        with closing(Store(self.root, decode)) as store:
            self.assertEqual(
                project([directive, alternate], store), {"created": 1, "conflict": 1}
            )
            self.assertEqual(project([directive], store), {"conflict": 1})
            self.assertEqual(store.counts(), {})

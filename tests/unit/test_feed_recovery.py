"""Read-only recovery for a partial write and a damaged private payload."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from aos.observe.reader import reader
from aos.plugins.telemetry.feeds import _page


class Recovery(unittest.TestCase):
    def test_unfinished_rollback_requires_writer(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "state.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE example(x)")
        journal = path.with_name("state.sqlite-journal")
        with self.assertRaises(OSError), reader(path):
            journal.write_bytes(b"pending")
        with self.assertRaises(OSError), reader(path):
            self.fail("snapshot must not open when recovery is pending")
        self.assertEqual(journal.read_bytes(), b"pending")

    def test_bad_payload_does_not_prevent_replay_or_scan(self):
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE changes(seq INTEGER PRIMARY KEY, entity,entity_key,change,at_us);
            CREATE TABLE observations(id INTEGER PRIMARY KEY, repo,subject,observed,payload);
            CREATE TABLE receipts(id INTEGER PRIMARY KEY, repo,attempt,payload);
            INSERT INTO observations VALUES
            (1,'r','other',1,'private'),
            (2,'r','report/v1',2,'{"rows":[{"pr":2,"issues":null}]}'),
            (3,'r','report/v1',3,'{"rows":[{"pr":3}],"complete":true}');
            INSERT INTO receipts VALUES (1,'r','first','["private"]'),(2,'r','second','{}');
            INSERT INTO changes VALUES (1,1,1,1,1),(2,1,2,1,2),(3,1,3,1,3),(4,6,1,1,4),(5,6,2,1,5);
        """)
        for name in ("refreshes", "revisions", "timers", "deliveries", "routing"):
            db.execute(f"CREATE TABLE {name}(id INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE mail(seq INTEGER PRIMARY KEY)")
        meta = {"source": "s", "generation": "g", "floor": 0, "high_water": 5}
        for scan in (None, 1):
            args = SimpleNamespace(
                source="s",
                generation="g",
                command="state",
                through=5,
                scan=scan,
                after=0,
                limit=8,
                max_bytes=65536,
            )
            code, page = _page(db, meta, args)
            self.assertEqual(code, 0)
            self.assertNotIn("private", json.dumps(page))
            items = [row["value"] for row in page["rows"]]
            self.assertNotIn("coverage", items[0])
            self.assertEqual(items[1]["coverage"], "unavailable")
            self.assertTrue(items[2]["complete"])
            self.assertEqual(items[3]["coverage"], "unavailable")
            self.assertNotIn("active", items[3])
            self.assertFalse(items[4]["active"])
            self.assertFalse(page["has_more"])

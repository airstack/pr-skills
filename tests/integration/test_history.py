"""Optional diagnostic history: bounds, cursors, gaps and traces."""

import json
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import click
from click.testing import CliRunner

from aos.core.activity import summary
from aos.core.context import Workspace
from aos.core.history import History, StaleCursor
from aos.plugins.events.commands import events

FLEET, PRODUCER = str(uuid.uuid4()), str(uuid.uuid4())


def event(parent=None, depth=0, root=None, **data):
    id_ = str(uuid.uuid4())
    return {
        "aos": 1,
        "v": 1,
        "id": id_,
        "root": root or id_,
        "parent": parent,
        "depth": depth,
        "type": "board.directive.created",
        "at_ms": 1,
        "fleet": FLEET,
        "epoch": 3,
        "producer": PRODUCER,
        "actor": {"seat": "s-1", "execution": "e-1"},
        "scope": "lane/deploy",
        "data": data,
    }


class HistoryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "events.sqlite"
        self.log = History(self.path, reserve_bytes=0)

    def test_activity_window_and_resume_do_not_leak_subjects(self):
        rows = [
            event(op="seat.status", code="read", elapsed_us=n)
            | {"type": "operation.completed", "at_ms": n}
            for n in range(22)
        ]
        self.assertEqual(self.log.append(rows), 22)
        result = summary(self.log, 1, budget=21)
        self.assertTrue(result["more"])
        self.assertEqual(result["calls"]["operation/seat.status"]["p95_us"], 19)
        self.assertNotIn("lane/deploy", json.dumps(result))
        self.assertEqual(summary(self.log, 1, result["cursor"])["scanned"], 1)

    def test_disabled_and_legacy_record(self):
        History(None).record("delivery.ack", "acked")
        with closing(sqlite3.connect(self.path)) as old, old:
            old.execute("CREATE TABLE event(kind TEXT, outcome TEXT)")
        self.log.record("delivery.ack", "acked")
        (only,) = self.log.read()["events"]
        self.assertEqual(
            (only["type"], only["data"]), ("delivery.ack", {"outcome": "acked"})
        )
        self.assertEqual(self.log.dropped, 0)

    def test_payload_is_allowlisted_and_invalid_events_become_gaps(self):
        bad = event()
        bad["parent"] = str(uuid.uuid4())  # depth 0 with a parent
        self.assertEqual(self.log.append([bad]), 0)
        self.log.append([event(op="ack", body="secret", key="raw op key", rev=4)])
        page = self.log.read()
        data = page["events"][0]["data"]
        self.assertEqual(set(data), {"op", "key", "rev"})
        self.assertNotIn("raw", data["key"])
        self.assertEqual(page["gaps"][0]["kind"], "invalid")
        self.assertEqual(self.log.dropped, 1)

    def test_scoped_cursor_pages_and_goes_stale_after_clear(self):
        self.log.append([event() for _ in range(3)])
        first = self.log.read(limit=2, fleet=FLEET)
        rest = self.log.read(first["cursor"], fleet=FLEET)
        self.assertEqual(len(first["events"]) + len(rest["events"]), 3)
        self.assertEqual(self.log.read(rest["cursor"], fleet=FLEET)["events"], [])
        with self.assertRaises(StaleCursor):
            self.log.read(rest["cursor"])  # different scope
        self.log.clear()
        with self.assertRaises(StaleCursor):
            self.log.read(rest["cursor"], fleet=FLEET)
        self.assertEqual(self.log.read()["gaps"][0]["kind"], "cleared")

    def test_prune_reports_gap_and_invalidates_older_cursor(self):
        self.log.append([event()])
        cursor = self.log.read()["cursor"].replace(".1.", ".0.")
        self.log.append([event()])
        self.assertEqual(self.log.prune(older_than_hours=0), 2)
        with self.assertRaises(StaleCursor):
            self.log.read(cursor)
        self.assertEqual(self.log.read()["gaps"][0]["kind"], "pruned")

    def test_size_ceiling_and_reserve_bound_writes(self):
        small = History(self.path, max_bytes=64 * 1024, reserve_bytes=0)
        for _ in range(40):
            small.append([event(op="x" * 60) for _ in range(50)])
        self.assertLess(self.path.stat().st_size, 128 * 1024)
        full = History(self.path, reserve_bytes=1 << 62)
        self.assertEqual(full.append([event()]), 0)
        self.assertEqual(full.dropped, 1)

    def test_trace_flags_missing_ancestors(self):
        root, child = event(), None
        child = event(parent=root["id"], depth=1, root=root["id"])
        orphan = event(parent=str(uuid.uuid4()), depth=2, root=root["id"])
        self.log.append([child, orphan])
        chain = self.log.trace(child["id"])
        self.assertEqual(len(chain["events"]), 2)
        self.assertEqual(chain["missing"], sorted([root["id"], orphan["parent"]]))

    def test_cli_reads_without_history_flag(self):
        self.log.append([event()])
        workspace = Workspace(self.root, decode=None)
        group = click.Group(commands=[events])
        run = lambda *args: CliRunner().invoke(group, ["events", *args], obj=workspace)
        page = json.loads(run("read").output)
        self.assertEqual(len(page["events"]), 1)
        self.assertEqual(run("read", "--after", "x.1.y").exit_code, 1)
        self.assertEqual(run("clear").exit_code, 2)
        self.assertEqual(json.loads(run("clear", "--yes").output), {"cleared": True})
        for name in ("", "read", "trace", "prune", "clear"):
            with patch("aos.core.history.sqlite3.connect", side_effect=AssertionError):
                result = CliRunner().invoke(events, [*filter(None, [name]), "--help"])
            self.assertIn("Example", result.output)

    def test_export_stops_at_original_tail_and_atoms_expire(self):
        batch = [event() for _ in range(5)]
        for i, item in enumerate(batch):
            item["actor"]["execution"] = f"execution-{i}"
        self.log.append(batch[:4])
        page = self.log.read(limit=2)
        self.assertTrue(page["more"])
        self.log.append(batch[4:])
        end = self.log.read(page["cursor"], limit=2)
        self.assertFalse(end["more"])
        self.assertEqual([r["seq"] for r in end["events"]], [3, 4])
        self.assertEqual(self.log.read(end["cursor"])["events"][0]["seq"], 5)
        self.log.prune(older_than_hours=0)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM atom").fetchone()[0], 0)
        self.path.unlink()
        with self.assertRaises(StaleCursor):
            self.log.read(end["cursor"])

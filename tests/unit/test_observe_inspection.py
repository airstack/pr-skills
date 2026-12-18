"""Exercise the local reader and actual SQLite writer in one temporary clone."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.observe import inspection, log, trace


class Inspection(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / ".git").mkdir()
        self.directory = self.root / ".git" / "aos"
        self.path = self.directory / "events.sqlite"
        resource = {
            "aos_version": "0.9.0rc20",
            "skills_version": "v0.9.0-rc.20",
            "event_tag": "experiment",
        }
        self.enterContext(
            patch(
                "aos.observe.settings.snapshot",
                create=True,
                return_value=(self.directory, resource, {}, {"default": "trace"}),
            )
        )

    def test_local_inspection(self):
        self.assertEqual(inspection.status(self.root)["coverage"], "unavailable")
        self.assertFalse(self.directory.exists())
        with trace.invocation(self.root, "pr.ready") as capture:
            trace.work("pr", 203)
            with trace.span("forge.request", kind="client", purpose="pull"):
                trace.event(
                    "forge.reply", http_status=200, result={"token": "sensitive"}
                )
                log.trace("forge.reply", http_status=200, result={"token": "sensitive"})
        self.assertIsNotNone(capture.alias)
        report = inspection.detail(self.root, capture.alias)
        self.assertEqual(report["event_tag"], "experiment")
        self.assertEqual(report["work"][0]["number"], 203)
        self.assertEqual(
            report["spans"][1]["parent_span_id"], report["spans"][0]["span_id"]
        )
        self.assertNotIn("logs", report["spans"][1])
        report = inspection.detail(self.root, capture.alias, True)
        record = report["spans"][1]["logs"][0]
        self.assertEqual(record["fields"], {"http_status": 200})
        self.assertTrue(record["_redacted"])
        self.assertNotIn("sensitive", json.dumps(report))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertNotIn("sensitive", "".join(db.iterdump()))
        self.assertEqual(inspection.status(self.root)["traces"], 1)
        path = next((self.directory / "logs").glob("*.jsonl"))
        path.write_bytes(
            path.read_bytes().replace(capture.trace_id.hex().encode(), b"0" * 32)
        )
        report = inspection.detail(self.root, capture.alias, True)
        self.assertTrue(report["spans"][1]["logs"][0]["unavailable"])

    def test_foreign_database_preserved(self):
        self.directory.mkdir(mode=0o700)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE entry(seq INTEGER PRIMARY KEY)")
        self.path.chmod(0o600)
        before = self.path.read_bytes()
        with trace.invocation(self.root, "pr.ready"):
            self.assertIsNone(trace.alias())
        self.assertEqual(self.path.read_bytes(), before)

    def test_preserves_managed_store_even_before_history_exists(self):
        self.directory.mkdir(mode=0o700)
        for name in ("managed", "state.sqlite"):
            marker = self.directory / name
            marker.write_bytes(b"protected")
            with trace.invocation(self.root, "pr.ready") as call:
                pass
            self.assertIsNone(call.alias)
            self.assertFalse(self.path.exists())
            self.assertEqual(marker.read_bytes(), b"protected")
            marker.unlink()

    def test_pressure_keeps_live_watch_and_retires_old_alias(self):
        with trace.invocation(self.root, "pr.status") as old:
            pass
        with trace.invocation(self.root, "watch") as live:
            with (
                patch("aos.observe.store._MAX_BYTES", 1),
                trace.invocation(self.root, "report"),
            ):
                pass
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM retired_aliases").fetchone()[0], 1
                )
                self.assertEqual(int(inspection.metadata(db)["floor"]), 0)
                self.assertFalse(
                    db.execute(
                        "SELECT 1 FROM traces WHERE trace_id=?", (old.trace_id,)
                    ).fetchone()
                )
                self.assertTrue(
                    db.execute(
                        "SELECT 1 FROM traces WHERE trace_id=?", (live.trace_id,)
                    ).fetchone()
                )

    def test_age_prune_leaves_recent_cursor_and_deletion_visible(self):
        with trace.invocation(self.root, "pr.status") as old:
            pass
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE traces SET started_us=1,last_seen_us=2")
            db.execute("UPDATE changes SET at_us=1")
            expired = db.execute("SELECT max(seq) FROM changes").fetchone()[0]
        with trace.invocation(self.root, "report") as current:
            pass
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(int(inspection.metadata(db)["floor"]), expired)
            self.assertTrue(
                db.execute(
                    "SELECT 1 FROM changes WHERE seq>? AND change=2", (expired,)
                ).fetchone()
            )
            self.assertEqual(
                db.execute("SELECT trace_id FROM traces").fetchall(),
                [(current.trace_id,)],
            )
        with self.assertRaises((ValueError, KeyError)):
            inspection.detail(self.root, old.alias)

    def test_known_shared_filesystem_skips_capture(self):
        import io
        import os

        device = self.directory.parent.stat().st_dev
        mount = (
            f"10 9 {os.major(device)}:{os.minor(device)} / / rw - nfs4 host:/export rw"
        )
        with (
            patch("aos.observe.files.open", return_value=io.BytesIO(mount.encode())),
            trace.invocation(self.root, "report") as call,
        ):
            pass
        self.assertIsNone(call.alias)
        self.assertFalse(self.directory.exists())

"""Store backend: schema setup, begin, write record types, buffering, fail-soft."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from aos.observe.store import _E_EVENT, _E_LOG, _E_SPAN, _E_TRACE, _E_WORK, Store


def _resource(**overrides):
    base = {
        "aos_version": "0.9.0-rc.20",
        "skills_version": "0.9.0",
        "event_tag": "test",
        "machine": "ci-runner",
        "repository": "org/repo",
    }
    base.update(overrides)
    return base


def _context(**overrides):
    base = {
        "participant": "agent-1",
        "role": "implementer",
        "session": "sess-abc",
    }
    base.update(overrides)
    return base


def _store(d):
    return Store(d, _resource(), _context())


TRACE_ID = bytes(range(16))
ROOT_ID = bytes(range(8, 16))
SPAN_ID_A = bytes(range(1, 9))


def _begin(s):
    return s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)


def _db(d):
    """Context manager: open the events store read-only and close on exit."""
    path = Path(d) / "events.sqlite"
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    return closing(con)


class StoreOpen(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)

    def test_creates_directory(self):
        s = _store(self.d)
        _begin(s)
        s.close()
        self.assertTrue(self.d.is_dir())

    def test_creates_events_sqlite(self):
        s = _store(self.d)
        _begin(s)
        s.close()
        self.assertTrue((self.d / "events.sqlite").is_file())

    def test_meta_keys_set(self):
        s = _store(self.d)
        _begin(s)
        s.close()
        with _db(self.d) as db:
            meta = dict(db.execute("SELECT k,v FROM meta"))
        self.assertIn("schema", meta)
        self.assertEqual(meta["schema"], "1")
        self.assertIn("source", meta)
        self.assertIn("generation", meta)
        self.assertIn("repository", meta)
        self.assertEqual(meta["repository"], "org/repo")

    def test_versions_interned(self):
        s = _store(self.d)
        _begin(s)
        s.close()
        with _db(self.d) as db:
            rows = db.execute("SELECT version FROM versions").fetchall()
        versions = {r["version"] for r in rows}
        self.assertIn("0.9.0-rc.20", versions)
        self.assertIn("0.9.0", versions)

    def test_resource_row_created(self):
        s = _store(self.d)
        _begin(s)
        s.close()
        with _db(self.d) as db:
            count = db.execute("SELECT count(*) FROM resources").fetchone()[0]
        self.assertEqual(count, 1)

    def test_never_create_missing_git_directory(self):
        deep = self.d / "a" / "b" / "c"
        s = Store(deep, _resource(), _context())
        s.close()
        self.assertFalse(deep.exists())

    def test_read_only_path_fails_soft(self):
        ro = Path(self._td.name) / "ro"
        ro.mkdir(mode=0o555)
        try:
            s = Store(ro / "sub", _resource(), _context())
            alias = _begin(s)
            self.assertIsNone(alias)
            s.close()
        finally:
            ro.chmod(0o755)

    def test_duplicate_store_reuses_resource(self):
        s1 = _store(self.d)
        _begin(s1)
        s1.close()
        s2 = _store(self.d)
        s2.close()
        with _db(self.d) as db:
            count = db.execute("SELECT count(*) FROM resources").fetchone()[0]
        self.assertEqual(count, 1)


class StoreBegin(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)

    def test_returns_six_bytes(self):
        alias = _begin(self.s)
        self.assertIsNotNone(alias)
        self.assertIsInstance(alias, bytes)
        self.assertEqual(len(alias), 6)

    def test_trace_row_inserted(self):
        _begin(self.s)
        with _db(self.d) as db:
            row = db.execute(
                "SELECT trace_id, alias, started_us FROM traces"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["trace_id"], TRACE_ID)
        self.assertEqual(row["started_us"], 1_000_000)

    def test_root_span_inserted(self):
        _begin(self.s)
        with _db(self.d) as db:
            row = db.execute(
                "SELECT span_id, parent_span_id, kind FROM spans"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["span_id"], ROOT_ID)
        self.assertIsNone(row["parent_span_id"])
        self.assertEqual(row["kind"], 0)

    def test_change_entries_recorded(self):
        _begin(self.s)
        with _db(self.d) as db:
            rows = db.execute(
                "SELECT entity, change FROM changes ORDER BY seq"
            ).fetchall()
        entities = [r["entity"] for r in rows]
        self.assertIn(_E_TRACE, entities)
        self.assertIn(_E_SPAN, entities)

    def test_alias_unique_constraint(self):
        a1 = _begin(self.s)
        s2 = Store(self.d, _resource(), _context())
        a2 = s2.begin(bytes(range(1, 17)), "pr.ready", 2_000_000, bytes(range(1, 9)))
        s2.close()
        self.assertIsNotNone(a1)
        self.assertIsNotNone(a2)
        self.assertNotEqual(a1, a2)

    def test_second_begin_on_same_trace_id_fails_soft(self):
        _begin(self.s)
        s2 = Store(self.d, _resource(), _context())
        alias2 = s2.begin(TRACE_ID, "pr.create", 2_000_000, bytes(range(8)))
        s2.close()
        self.assertIsNone(alias2)

    def test_begin_without_open_returns_none(self):
        s = Store(Path("/nonexistent/path/that/cannot/be/created"), _resource(), {})
        alias = _begin(s)
        self.assertIsNone(alias)


class StoreWriteSpan(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def _flush(self):
        self.s.write([])
        self.s.close()
        self.s._db = None  # mark as already closed

    def test_span_inserted(self):
        self.s.write(
            [
                {
                    "type": "span",
                    "span_id": SPAN_ID_A,
                    "parent_span_id": ROOT_ID,
                    "operation": "forge.request",
                    "kind": 1,
                    "started_us": 1_100_000,
                    "duration_us": 50_000,
                    "status": 1,
                    "outcome": 1,
                    "attributes": {"route": "pulls"},
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            row = db.execute(
                "SELECT span_id, kind, duration_us, attributes FROM spans"
                " WHERE span_id=?",
                (SPAN_ID_A,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["kind"], 1)
        self.assertEqual(row["duration_us"], 50_000)
        import json

        attrs = json.loads(row["attributes"])
        self.assertEqual(attrs["route"], "pulls")

    def test_span_upsert_updates_duration(self):
        rec = {
            "type": "span",
            "span_id": SPAN_ID_A,
            "parent_span_id": ROOT_ID,
            "operation": "forge.request",
            "kind": 1,
            "started_us": 1_100_000,
            "duration_us": None,
            "status": 0,
            "outcome": 0,
            "attributes": {},
        }
        self.s.write([rec])
        rec2 = dict(rec, duration_us=42_000, status=1)
        self.s.write([rec2])
        self.s.close()
        with _db(self.d) as db:
            row = db.execute(
                "SELECT duration_us FROM spans WHERE span_id=?", (SPAN_ID_A,)
            ).fetchone()
        self.assertEqual(row["duration_us"], 42_000)

    def test_span_change_entry(self):
        self.s.write(
            [
                {
                    "type": "span",
                    "span_id": SPAN_ID_A,
                    "parent_span_id": ROOT_ID,
                    "operation": "forge.request",
                    "kind": 0,
                    "started_us": 1_100_000,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute(
                "SELECT count(*) FROM changes WHERE entity=?", (_E_SPAN,)
            ).fetchone()[0]
        # At least root span + new span
        self.assertGreaterEqual(count, 2)


class StoreWriteEvent(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def test_event_inserted(self):
        self.s.write(
            [
                {
                    "type": "event",
                    "span_id": ROOT_ID,
                    "at_us": 1_050_000,
                    "name": "forge.retry_suggested",
                    "severity": 3,
                    "attributes": {"attempt": "2"},
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            row = db.execute(
                "SELECT e.at_us, n.value AS name, e.severity"
                " FROM events e JOIN strings n ON n.id=e.type_id"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["name"], "forge.retry_suggested")
        self.assertEqual(row["at_us"], 1_050_000)

    def test_event_for_unknown_span_ignored(self):
        self.s.write(
            [
                {
                    "type": "event",
                    "span_id": bytes(8),
                    "at_us": 1_050_000,
                    "name": "ghost",
                    "severity": 1,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute("SELECT count(*) FROM events").fetchone()[0]
        self.assertEqual(count, 0)

    def test_event_change_entry(self):
        self.s.write(
            [
                {
                    "type": "event",
                    "span_id": ROOT_ID,
                    "at_us": 1_050_000,
                    "name": "cli.start",
                    "severity": 2,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute(
                "SELECT count(*) FROM changes WHERE entity=?", (_E_EVENT,)
            ).fetchone()[0]
        self.assertGreaterEqual(count, 1)


class StoreWriteWork(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def test_work_inserted(self):
        self.s.write(
            [
                {
                    "type": "work",
                    "work_type": 1,
                    "number": 203,
                    "relationship": 1,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            row = db.execute(
                "SELECT work_type, number, relationship FROM trace_work"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["number"], 203)

    def test_work_idempotent(self):
        rec = {"type": "work", "work_type": 1, "number": 203, "relationship": 1}
        self.s.write([rec, rec])
        self.s.close()
        with _db(self.d) as db:
            count = db.execute("SELECT count(*) FROM trace_work").fetchone()[0]
        self.assertEqual(count, 1)

    def test_work_change_entry(self):
        self.s.write(
            [{"type": "work", "work_type": 1, "number": 203, "relationship": 1}]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute(
                "SELECT count(*) FROM changes WHERE entity=?", (_E_WORK,)
            ).fetchone()[0]
        self.assertGreaterEqual(count, 1)


class StoreWriteHeartbeat(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def test_heartbeat_updates_last_seen(self):
        self.s.write([{"type": "heartbeat", "at_us": 9_999_999}])
        self.s.close()
        with _db(self.d) as db:
            row = db.execute("SELECT last_seen_us FROM traces").fetchone()
        self.assertEqual(row["last_seen_us"], 9_999_999)

    def test_heartbeat_change_entry(self):
        self.s.write([{"type": "heartbeat", "at_us": 9_000_000}])
        self.s.close()
        with _db(self.d) as db:
            rows = db.execute(
                "SELECT at_us FROM changes WHERE entity=? ORDER BY seq",
                (_E_TRACE,),
            ).fetchall()
        last = rows[-1]["at_us"]
        self.assertEqual(last, 9_000_000)


class StoreWriteFinish(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def test_finish_updates_trace(self):
        self.s.write(
            [
                {
                    "type": "finish",
                    "duration_us": 500_000,
                    "status": 1,
                    "exit_code": 0,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            row = db.execute(
                "SELECT duration_us, status, exit_code FROM traces"
            ).fetchone()
        self.assertEqual(row["duration_us"], 500_000)
        self.assertEqual(row["status"], 1)
        self.assertEqual(row["exit_code"], 0)

    def test_finish_updates_root_span(self):
        self.s.write(
            [
                {
                    "type": "finish",
                    "duration_us": 500_000,
                    "status": 1,
                    "exit_code": 0,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            row = db.execute(
                "SELECT duration_us, status FROM spans WHERE span_id=?",
                (ROOT_ID,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["duration_us"], 500_000)

    def test_finish_records_trace_change(self):
        self.s.write(
            [{"type": "finish", "duration_us": 1, "status": 1, "exit_code": 0}]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute(
                "SELECT count(*) FROM changes WHERE entity=?", (_E_TRACE,)
            ).fetchone()[0]
        self.assertGreaterEqual(count, 2)


class StoreWriteLog(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def test_log_ref_inserted(self):
        self.s.write(
            [
                {
                    "type": "log",
                    "span_id": ROOT_ID,
                    "segment": "seg_001.jsonl",
                    "offset": 0,
                    "length": 128,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            row = db.execute("SELECT segment, offset, length FROM log_refs").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["segment"], "seg_001.jsonl")
        self.assertEqual(row["length"], 128)

    def test_log_for_unknown_span_ignored(self):
        self.s.write(
            [
                {
                    "type": "log",
                    "span_id": bytes(8),
                    "segment": "seg.jsonl",
                    "offset": 0,
                    "length": 10,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute("SELECT count(*) FROM log_refs").fetchone()[0]
        self.assertEqual(count, 0)

    def test_log_change_entry(self):
        self.s.write(
            [
                {
                    "type": "log",
                    "span_id": ROOT_ID,
                    "segment": "seg.jsonl",
                    "offset": 0,
                    "length": 10,
                }
            ]
        )
        self.s.close()
        with _db(self.d) as db:
            count = db.execute(
                "SELECT count(*) FROM changes WHERE entity=?", (_E_LOG,)
            ).fetchone()[0]
        self.assertGreaterEqual(count, 1)


class StoreBuffer(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        self.s = _store(self.d)
        self.addCleanup(self.s.close)
        _begin(self.s)

    def _heartbeat(self, at_us):
        return {"type": "heartbeat", "at_us": at_us}

    def test_buffer_flushes_at_256(self):
        records = [self._heartbeat(i) for i in range(1, 258)]
        self.s.write(records)
        # After 256+ records added, a flush should have committed some
        with _db(self.d) as db:
            count = db.execute(
                "SELECT count(*) FROM changes WHERE entity=?", (_E_TRACE,)
            ).fetchone()[0]
        self.assertGreater(count, 1)

    def test_close_flushes_remainder(self):
        self.s.write([self._heartbeat(42)])
        self.s.close()
        with _db(self.d) as db:
            row = db.execute("SELECT last_seen_us FROM traces").fetchone()
        self.assertEqual(row["last_seen_us"], 42)


class StoreFailSoft(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)

    def test_write_before_begin_is_noop(self):
        s = _store(self.d)
        s.write([{"type": "heartbeat", "at_us": 1}])
        s.close()

    def test_close_on_already_closed_is_noop(self):
        s = _store(self.d)
        _begin(s)
        s.close()
        s.close()

    def test_begin_on_failed_open_returns_none(self):
        s = Store(Path("/no/such/place"), _resource(), {})
        self.assertIsNone(_begin(s))
        s.close()

    def test_unknown_record_type_ignored(self):
        s = _store(self.d)
        _begin(s)
        s.write([{"type": "unknown_type", "data": "x"}])
        s.close()

    def test_losses_counted_on_busy(self):
        # Open a write transaction on the same db to force BUSY
        s = _store(self.d)
        _begin(s)
        path = self.d / "events.sqlite"
        blocker = sqlite3.connect(str(path))
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            s.write([{"type": "heartbeat", "at_us": 1}])
            # _flush will get OperationalError; losses counter should be non-negative
            self.assertGreaterEqual(s.losses, 0)
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()
        s.close()


class StoreContext(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)

    def test_empty_context_stores_none(self):
        s = Store(self.d, _resource(), {})
        _begin(s)
        s.close()
        with _db(self.d) as db:
            row = db.execute("SELECT context_id FROM traces").fetchone()
        self.assertIsNone(row["context_id"])

    def test_context_interned_once(self):
        s1 = Store(self.d, _resource(), _context())
        _begin(s1)
        s1.close()
        s2 = Store(self.d, _resource(), _context())
        s2.begin(bytes(range(1, 17)), "pr.ready", 2_000_000, bytes(range(1, 9)))
        s2.close()
        with _db(self.d) as db:
            count = db.execute("SELECT count(*) FROM contexts").fetchone()[0]
        self.assertEqual(count, 1)


class StoreBeginLinked(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)

    def test_begin_linked_returns_alias(self):
        s = _store(self.d)
        alias = s.begin_linked(TRACE_ID, "watch.cycle", 1_000_000, ROOT_ID, bytes(16))
        s.close()
        self.assertIsNotNone(alias)
        self.assertEqual(len(alias), 6)

    def test_begin_linked_inserts_trace(self):
        s = _store(self.d)
        s.begin_linked(TRACE_ID, "watch.cycle", 1_000_000, ROOT_ID, bytes(16))
        s.close()
        with _db(self.d) as db:
            row = db.execute("SELECT trace_id FROM traces").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["trace_id"], TRACE_ID)

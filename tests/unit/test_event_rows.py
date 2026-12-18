"""Snapshot serializer tests: exercise real Store writer and read-only replay."""

import base64
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from aos.observe.store import Store
from aos.plugins.telemetry.event_rows import snapshot

# Entity codes (mirror store constants; kept here to test the public surface)
_E_TRACE = 1
_E_SPAN = 2
_E_EVENT = 3
_E_WORK = 4
_E_LOG = 5

TRACE_ID = bytes(range(16))
ROOT_ID = bytes(range(8, 16))
SPAN_ID_A = bytes(range(1, 9))
SPAN_ID_B = bytes(range(2, 10))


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
        "skill": "pr-review",
        "lane": "fast",
        "harness": "claude",
        "session": "sess-abc",
        "worktree": "/repo/main",
    }
    base.update(overrides)
    return base


def _store(d):
    return Store(d, _resource(), _context())


def _open(d):
    path = Path(d) / "events.sqlite"
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    return closing(con)


def _b64(blob):
    return base64.urlsafe_b64encode(blob).rstrip(b"=").decode()


class SnapshotTrace(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
            [{"type": "finish", "duration_us": 500_000, "status": 1, "exit_code": 0}]
        )
        s.close()

    def _db(self):
        return _open(self.d)

    def test_trace_entity(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        self.assertIsNotNone(result)
        self.assertEqual(result["entity"], "trace")

    def test_trace_id_lower_hex(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        self.assertEqual(result["trace_id"], TRACE_ID.hex())
        self.assertEqual(len(result["trace_id"]), 32)

    def test_trace_alias_base64url(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id, alias FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        expected = _b64(bytes(row["alias"]))
        self.assertEqual(result["alias"], expected)
        self.assertEqual(len(result["alias"]), 8)

    def test_trace_operation(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        self.assertEqual(result["operation"], "pr.create")

    def test_trace_timing(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        self.assertEqual(result["started_us"], 1_000_000)
        self.assertEqual(result["duration_us"], 500_000)
        self.assertEqual(result["exit_code"], 0)

    def test_trace_resource_resolved(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        r = result["resource"]
        self.assertIsNotNone(r)
        self.assertEqual(r["aos_version"], "0.9.0-rc.20")
        self.assertEqual(r["skills_version"], "0.9.0")
        self.assertEqual(r["event_tag"], "test")
        self.assertEqual(r["machine"], "ci-runner")

    def test_trace_context_resolved(self):
        with self._db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        c = result["context"]
        self.assertIsNotNone(c)
        self.assertEqual(c["participant"], "agent-1")
        self.assertEqual(c["role"], "implementer")
        self.assertEqual(c["session"], "sess-abc")
        self.assertEqual(c["worktree"], "/repo/main")

    def test_trace_absent_returns_none(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_TRACE, 999_999)
        self.assertIsNone(result)

    def test_trace_null_context_allowed(self):
        d2 = Path(self._td.name) / "aos2"
        s = Store(d2, _resource(), {})
        s.begin(bytes(range(1, 17)), "pr.ready", 2_000_000, ROOT_ID)
        s.close()
        with _open(d2) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT id FROM traces").fetchone()
            result = snapshot(db, _E_TRACE, row["id"])
        self.assertIsNone(result["context"])


class SnapshotSpan(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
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
        s.close()

    def _db(self):
        return _open(self.d)

    def _span_key(self, db):
        return db.execute(
            "SELECT id FROM spans WHERE span_id=?", (SPAN_ID_A,)
        ).fetchone()["id"]

    def test_span_entity(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        self.assertEqual(result["entity"], "span")

    def test_span_id_hex(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        self.assertEqual(result["span_id"], SPAN_ID_A.hex())

    def test_span_parent_id_hex(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        self.assertEqual(result["parent_span_id"], ROOT_ID.hex())

    def test_root_span_has_null_parent(self):
        with self._db() as db:
            db.execute("BEGIN")
            root_key = db.execute(
                "SELECT id FROM spans WHERE span_id=?", (ROOT_ID,)
            ).fetchone()["id"]
            result = snapshot(db, _E_SPAN, root_key)
        self.assertIsNone(result["parent_span_id"])

    def test_span_trace_ref(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        t = result["trace"]
        self.assertEqual(t["trace_id"], TRACE_ID.hex())
        self.assertEqual(len(t["alias"]), 8)

    def test_span_operation(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        self.assertEqual(result["operation"], "forge.request")

    def test_span_timing_and_outcome(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        self.assertEqual(result["started_us"], 1_100_000)
        self.assertEqual(result["duration_us"], 50_000)
        self.assertEqual(result["outcome"], 1)

    def test_span_attributes_decoded(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, self._span_key(db))
        self.assertIsInstance(result["attributes"], dict)
        self.assertEqual(result["attributes"]["route"], "pulls")

    def test_span_absent_returns_none(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_SPAN, 999_999)
        self.assertIsNone(result)

    def test_span_no_attributes_is_none(self):
        d2 = Path(self._td.name) / "aos2"
        s = _store(d2)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
            [
                {
                    "type": "span",
                    "span_id": SPAN_ID_B,
                    "parent_span_id": ROOT_ID,
                    "operation": "action",
                    "kind": 0,
                    "started_us": 1_050_000,
                }
            ]
        )
        s.close()
        with _open(d2) as db:
            db.execute("BEGIN")
            key = db.execute(
                "SELECT id FROM spans WHERE span_id=?", (SPAN_ID_B,)
            ).fetchone()["id"]
            result = snapshot(db, _E_SPAN, key)
        self.assertIsNone(result["attributes"])


class SnapshotEvent(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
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
        s.close()

    def _db(self):
        return _open(self.d)

    def _event_key(self, db):
        return db.execute("SELECT id FROM events LIMIT 1").fetchone()["id"]

    def test_event_entity(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, self._event_key(db))
        self.assertEqual(result["entity"], "event")

    def test_event_type_name(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, self._event_key(db))
        self.assertEqual(result["type"], "forge.retry_suggested")

    def test_event_severity(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, self._event_key(db))
        self.assertEqual(result["severity"], 3)

    def test_event_timing(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, self._event_key(db))
        self.assertEqual(result["at_us"], 1_050_000)

    def test_event_span_ref(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, self._event_key(db))
        s = result["span"]
        self.assertEqual(s["span_id"], ROOT_ID.hex())
        self.assertEqual(s["trace_id"], TRACE_ID.hex())
        self.assertIsNotNone(s["alias"])

    def test_event_attributes_decoded(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, self._event_key(db))
        self.assertEqual(result["attributes"]["attempt"], "2")

    def test_event_absent_returns_none(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_EVENT, 999_999)
        self.assertIsNone(result)


class SnapshotWork(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
            [
                {"type": "work", "work_type": 1, "number": 203, "relationship": 1},
                {"type": "work", "work_type": 2, "number": 42, "relationship": 1},
            ]
        )
        s.close()

    def _db(self):
        return _open(self.d)

    def _trace_key(self, db):
        return db.execute("SELECT id FROM traces").fetchone()["id"]

    def test_work_entity(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_WORK, self._trace_key(db))
        self.assertEqual(result["entity"], "work")

    def test_work_links_present(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_WORK, self._trace_key(db))
        self.assertIsInstance(result["links"], list)
        self.assertEqual(len(result["links"]), 2)

    def test_work_link_fields(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_WORK, self._trace_key(db))
        numbers = {lk["number"] for lk in result["links"]}
        self.assertIn(203, numbers)
        self.assertIn(42, numbers)

    def test_work_links_ordered(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_WORK, self._trace_key(db))
        pairs = [(lk["work_type"], lk["number"]) for lk in result["links"]]
        self.assertEqual(pairs, sorted(pairs))

    def test_work_absent_returns_none(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_WORK, 999_999)
        self.assertIsNone(result)

    def test_work_trace_key_returned(self):
        with self._db() as db:
            db.execute("BEGIN")
            tk = self._trace_key(db)
            result = snapshot(db, _E_WORK, tk)
        self.assertEqual(result["trace_key"], tk)


class SnapshotLog(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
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
        s.close()

    def _db(self):
        return _open(self.d)

    def _log_key(self, db):
        return db.execute("SELECT id FROM log_refs LIMIT 1").fetchone()["id"]

    def test_log_entity(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_LOG, self._log_key(db))
        self.assertEqual(result["entity"], "log")

    def test_log_length(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_LOG, self._log_key(db))
        self.assertEqual(result["length"], 128)

    def test_log_no_segment_path(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_LOG, self._log_key(db))
        self.assertNotIn("segment", result)
        self.assertNotIn("offset", result)

    def test_log_span_ref(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_LOG, self._log_key(db))
        s = result["span"]
        self.assertEqual(s["span_id"], ROOT_ID.hex())
        self.assertEqual(s["trace_id"], TRACE_ID.hex())

    def test_log_absent_returns_none(self):
        with self._db() as db:
            db.execute("BEGIN")
            result = snapshot(db, _E_LOG, 999_999)
        self.assertIsNone(result)


class SnapshotUnknownEntity(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)
        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.close()

    def test_unknown_entity_returns_none(self):
        with _open(self.d) as db:
            db.execute("BEGIN")
            result = snapshot(db, 99, 1)
        self.assertIsNone(result)

    def test_entity_zero_returns_none(self):
        with _open(self.d) as db:
            db.execute("BEGIN")
            result = snapshot(db, 0, 1)
        self.assertIsNone(result)


class SnapshotReplay(unittest.TestCase):
    """Write, close and replay from a fresh read connection — simulates the feed consumer."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name) / "aos"
        self.addCleanup(self._td.cleanup)

        s = _store(self.d)
        s.begin(TRACE_ID, "pr.create", 1_000_000, ROOT_ID)
        s.write(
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
                },
                {
                    "type": "event",
                    "span_id": SPAN_ID_A,
                    "at_us": 1_120_000,
                    "name": "forge.rate_limit",
                    "severity": 2,
                },
                {"type": "work", "work_type": 1, "number": 203, "relationship": 1},
                {
                    "type": "log",
                    "span_id": ROOT_ID,
                    "segment": "seg_001.jsonl",
                    "offset": 0,
                    "length": 64,
                },
                {"type": "finish", "duration_us": 500_000, "status": 1, "exit_code": 0},
            ]
        )
        s.close()

    def _keys(self):
        with _open(self.d) as db:
            db.execute("BEGIN")
            trace_key = db.execute("SELECT id FROM traces").fetchone()["id"]
            span_a_key = db.execute(
                "SELECT id FROM spans WHERE span_id=?", (SPAN_ID_A,)
            ).fetchone()["id"]
            event_key = db.execute("SELECT id FROM events LIMIT 1").fetchone()["id"]
            log_key = db.execute("SELECT id FROM log_refs LIMIT 1").fetchone()["id"]
        return trace_key, span_a_key, event_key, log_key

    def test_replay_all_entities(self):
        trace_key, span_a_key, event_key, log_key = self._keys()
        with _open(self.d) as db:
            db.execute("BEGIN")
            t = snapshot(db, _E_TRACE, trace_key)
            sp = snapshot(db, _E_SPAN, span_a_key)
            ev = snapshot(db, _E_EVENT, event_key)
            wk = snapshot(db, _E_WORK, trace_key)
            lg = snapshot(db, _E_LOG, log_key)

        self.assertEqual(t["entity"], "trace")
        self.assertEqual(t["operation"], "pr.create")
        self.assertEqual(t["duration_us"], 500_000)

        self.assertEqual(sp["entity"], "span")
        self.assertEqual(sp["operation"], "forge.request")
        self.assertEqual(sp["trace"]["trace_id"], TRACE_ID.hex())

        self.assertEqual(ev["entity"], "event")
        self.assertEqual(ev["type"], "forge.rate_limit")
        self.assertEqual(ev["span"]["span_id"], SPAN_ID_A.hex())

        self.assertEqual(wk["entity"], "work")
        self.assertEqual(len(wk["links"]), 1)
        self.assertEqual(wk["links"][0]["number"], 203)

        self.assertEqual(lg["entity"], "log")
        self.assertEqual(lg["length"], 64)
        self.assertNotIn("segment", lg)

    def test_replay_alias_consistency(self):
        trace_key, span_a_key, event_key, _ = self._keys()
        with _open(self.d) as db:
            db.execute("BEGIN")
            t = snapshot(db, _E_TRACE, trace_key)
            sp = snapshot(db, _E_SPAN, span_a_key)
            ev = snapshot(db, _E_EVENT, event_key)

        self.assertEqual(t["alias"], sp["trace"]["alias"])
        self.assertEqual(t["alias"], ev["span"]["alias"])

    def test_replay_changes_feed_covers_all(self):
        """Changes table has entries for each entity type written."""
        with _open(self.d) as db:
            db.execute("BEGIN")
            entities = {
                r["entity"]
                for r in db.execute("SELECT DISTINCT entity FROM changes").fetchall()
            }
        self.assertIn(_E_TRACE, entities)
        self.assertIn(_E_SPAN, entities)
        self.assertIn(_E_EVENT, entities)
        self.assertIn(_E_WORK, entities)
        self.assertIn(_E_LOG, entities)

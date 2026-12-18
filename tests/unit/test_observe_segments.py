import json
import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from aos.observe import segments
from aos.observe.segments import _logs_dir, append, read
from aos.observe.trace import _FIELDS as _ALLOWLIST


def _make_dir():
    td = TemporaryDirectory()
    return td, Path(td.name)


TRACE = bytes(range(16))
SPAN = bytes(range(8))


def _append(directory, *, name="test.event", fields=None, **overrides):
    kwargs = {
        "trace_id": TRACE,
        "span_id": SPAN,
        "at_us": 1_000_000,
        "component": "test",
        "severity": "debug",
        "sequence": 1,
        "name": name,
        "fields": fields or {},
    }
    kwargs.update(overrides)
    return append(directory, **kwargs)


class SegmentCreate(unittest.TestCase):
    def setUp(self):
        self._td = TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.directory = Path(self._td.name)
        # Flush any cached writer for this directory from other tests
        key = str(self.directory.resolve())
        old = segments._writers.pop(key, None)
        if old:
            old.close()

    def test_append_returns_segment_offset_length(self):
        result = _append(self.directory)
        self.assertIsNotNone(result)
        seg, offset, length = result
        self.assertIsInstance(seg, str)
        self.assertTrue(seg.endswith(".jsonl"))
        self.assertEqual(offset, 0)
        self.assertGreater(length, 0)

    def test_logs_dir_created_with_restricted_permissions(self):
        _append(self.directory)
        logs = _logs_dir(self.directory)
        self.assertTrue(logs.is_dir())
        mode = stat.S_IMODE(os.stat(str(logs)).st_mode)
        self.assertEqual(mode, 0o700)

    def test_segment_file_has_restricted_permissions(self):
        result = _append(self.directory)
        self.assertIsNotNone(result)
        seg = result[0]
        path = _logs_dir(self.directory) / seg
        mode = stat.S_IMODE(os.stat(str(path)).st_mode)
        self.assertEqual(mode, 0o600)

    def test_consecutive_appends_increase_offset(self):
        r1 = _append(self.directory, sequence=1)
        r2 = _append(self.directory, sequence=2)
        self.assertIsNotNone(r1)
        self.assertIsNotNone(r2)
        seg1, off1, len1 = r1
        seg2, off2, _len2 = r2
        self.assertEqual(seg1, seg2)
        self.assertEqual(off2, off1 + len1)

    def test_offset_matches_file_position(self):
        r1 = _append(self.directory, sequence=1)
        r2 = _append(self.directory, sequence=2)
        self.assertIsNotNone(r1)
        self.assertIsNotNone(r2)
        seg, off1, len1 = r1
        _, off2, len2 = r2
        path = _logs_dir(self.directory) / seg
        with open(str(path), "rb") as f:
            content = f.read()
        self.assertEqual(len(content), off2 + len2)
        self.assertEqual(content[off1 : off1 + len1], content[off1 : off1 + len1])
        line1 = json.loads(content[off1 : off1 + len1].decode())
        line2 = json.loads(content[off2 : off2 + len2].decode())
        self.assertEqual(line1["sequence"], 1)
        self.assertEqual(line2["sequence"], 2)

    def test_line_ends_with_newline(self):
        result = _append(self.directory)
        self.assertIsNotNone(result)
        seg, offset, length = result
        path = _logs_dir(self.directory) / seg
        with open(str(path), "rb") as f:
            f.seek(offset)
            data = f.read(length)
        self.assertTrue(data.endswith(b"\n"))

    def test_written_json_contains_required_fields(self):
        result = _append(
            self.directory,
            trace_id=TRACE,
            span_id=SPAN,
            at_us=9_999_999,
            component="forge",
            severity="info",
            sequence=7,
            name="forge.request",
        )
        self.assertIsNotNone(result)
        seg, offset, length = result
        path = _logs_dir(self.directory) / seg
        with open(str(path), "rb") as f:
            f.seek(offset)
            record = json.loads(f.read(length))
        self.assertEqual(record["trace_id"], TRACE.hex())
        self.assertEqual(record["span_id"], SPAN.hex())
        self.assertEqual(record["at_us"], 9_999_999)
        self.assertEqual(record["component"], "forge")
        self.assertEqual(record["severity"], "info")
        self.assertEqual(record["sequence"], 7)
        self.assertEqual(record["name"], "forge.request")

    def test_same_segment_reused_within_process(self):
        r1 = _append(self.directory, sequence=1)
        r2 = _append(self.directory, sequence=2)
        r3 = _append(self.directory, sequence=3)
        self.assertIsNotNone(r1)
        self.assertIsNotNone(r2)
        self.assertIsNotNone(r3)
        self.assertEqual(r1[0], r2[0])
        self.assertEqual(r2[0], r3[0])


class Redaction(unittest.TestCase):
    def setUp(self):
        self._td = TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.directory = Path(self._td.name)
        key = str(self.directory.resolve())
        old = segments._writers.pop(key, None)
        if old:
            old.close()

    def _record(self, fields):
        result = _append(self.directory, fields=fields)
        self.assertIsNotNone(result)
        seg, offset, length = result
        path = _logs_dir(self.directory) / seg
        with open(str(path), "rb") as f:
            f.seek(offset)
            return json.loads(f.read(length))

    def test_allowed_fields_pass_through(self):
        record = self._record({"route": "review", "http_status": 200, "attempt": 1})
        self.assertEqual(record["fields"]["route"], "review")
        self.assertEqual(record["fields"]["http_status"], 200)
        self.assertEqual(record["fields"]["attempt"], 1)
        self.assertNotIn("_redacted", record)

    def test_disallowed_fields_are_dropped(self):
        record = self._record({"token": "secret", "password": "hunter2"})
        self.assertEqual(record["fields"], {})
        self.assertTrue(record["_redacted"])

    def test_mixed_fields_keeps_allowed_marks_redacted(self):
        record = self._record(
            {"route": "merge", "auth_header": "Bearer tok", "code": 0}
        )
        self.assertIn("route", record["fields"])
        self.assertIn("code", record["fields"])
        self.assertNotIn("auth_header", record["fields"])
        self.assertTrue(record["_redacted"])

    def test_empty_fields_no_redacted_marker(self):
        record = self._record({})
        self.assertEqual(record["fields"], {})
        self.assertNotIn("_redacted", record)

    def test_allowlist_excludes_known_sensitive_names(self):
        sensitive = [
            "token",
            "password",
            "secret",
            "api_key",
            "credential",
            "cookie",
            "auth",
            "authorization",
            "private_key",
        ]
        for name in sensitive:
            self.assertNotIn(name, _ALLOWLIST, f"{name!r} must not be in allowlist")

    def test_allowlist_includes_safe_diagnostic_names(self):
        safe = ["route", "http_status", "attempt", "pr", "outcome", "code"]
        for name in safe:
            self.assertIn(name, _ALLOWLIST, f"{name!r} should be in allowlist")


class Read(unittest.TestCase):
    def setUp(self):
        self._td = TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.directory = Path(self._td.name)
        key = str(self.directory.resolve())
        old = segments._writers.pop(key, None)
        if old:
            old.close()

    def test_read_returns_written_bytes(self):
        result = _append(self.directory, name="read.test")
        self.assertIsNotNone(result)
        seg, offset, length = result
        data = read(self.directory, seg, offset, length)
        self.assertIsNotNone(data)
        self.assertEqual(len(data), length)
        record = json.loads(data)
        self.assertEqual(record["name"], "read.test")

    def test_read_multiple_records(self):
        r1 = _append(self.directory, sequence=1, name="ev.one")
        r2 = _append(self.directory, sequence=2, name="ev.two")
        self.assertIsNotNone(r1)
        self.assertIsNotNone(r2)
        d1 = read(self.directory, r1[0], r1[1], r1[2])
        d2 = read(self.directory, r2[0], r2[1], r2[2])
        self.assertIsNotNone(d1)
        self.assertIsNotNone(d2)
        self.assertEqual(json.loads(d1)["name"], "ev.one")
        self.assertEqual(json.loads(d2)["name"], "ev.two")

    def test_read_missing_segment_returns_none(self):
        result = read(self.directory, "seg_nonexistent.jsonl", 0, 10)
        self.assertIsNone(result)

    def test_read_wrong_offset_returns_none(self):
        result = _append(self.directory)
        self.assertIsNotNone(result)
        seg, offset, length = result
        # offset past end of file
        data = read(self.directory, seg, offset + length + 1, length)
        self.assertIsNone(data)

    def test_read_incomplete_line_returns_none(self):
        # Write a file without a trailing newline directly
        logs = _logs_dir(self.directory)
        logs.mkdir(mode=0o700, exist_ok=True)
        path = logs / "seg_bad.jsonl"
        raw = b'{"name":"x"}'  # no newline
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, raw)
        os.close(fd)
        data = read(self.directory, "seg_bad.jsonl", 0, len(raw))
        self.assertIsNone(data)

    def test_read_rejects_symlink(self):
        result = _append(self.directory, name="sym.test")
        self.assertIsNotNone(result)
        seg, offset, length = result
        logs = _logs_dir(self.directory)
        link_name = "seg_link.jsonl"
        os.symlink(str(logs / seg), str(logs / link_name))
        data = read(self.directory, link_name, offset, length)
        self.assertIsNone(data)

    def test_read_rejects_wrong_permissions(self):
        logs = _logs_dir(self.directory)
        logs.mkdir(mode=0o700, exist_ok=True)
        path = logs / "seg_wide.jsonl"
        line = b'{"name":"wide"}\n'
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, line)
        os.close(fd)
        data = read(self.directory, "seg_wide.jsonl", 0, len(line))
        self.assertIsNone(data)


class Pruning(unittest.TestCase):
    def setUp(self):
        self._td = TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.directory = Path(self._td.name)
        key = str(self.directory.resolve())
        old = segments._writers.pop(key, None)
        if old:
            old.close()

    def _write_segment(self, name, size, mtime):
        """Write a fake segment of a given size with an explicit mtime."""
        logs = _logs_dir(self.directory)
        logs.mkdir(mode=0o700, exist_ok=True)
        path = logs / name
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, b"\n" * size)
        os.close(fd)
        os.utime(str(path), (mtime, mtime))

    def test_old_segments_pruned_on_new_writer(self):
        import time

        old_mtime = time.time() - segments._MAX_AGE_SECONDS - 10
        self._write_segment("seg_old1.jsonl", 100, old_mtime)
        self._write_segment("seg_old2.jsonl", 100, old_mtime)
        # Trigger pruning via append (which creates a new writer)
        _append(self.directory)
        logs = _logs_dir(self.directory)
        remaining = [n for n in os.listdir(str(logs)) if n.startswith(segments._PREFIX)]
        self.assertNotIn("seg_old1.jsonl", remaining)
        self.assertNotIn("seg_old2.jsonl", remaining)

    def test_oversized_segments_pruned_on_new_writer(self):
        import time

        now = time.time()
        big_size = int(segments._MAX_TOTAL_BYTES * 0.6)
        self._write_segment("seg_big1.jsonl", big_size, now - 100)
        self._write_segment("seg_big2.jsonl", big_size, now - 50)
        _append(self.directory)
        logs = _logs_dir(self.directory)
        remaining = [n for n in os.listdir(str(logs)) if n.startswith(segments._PREFIX)]
        # oldest big segment should be pruned
        self.assertNotIn("seg_big1.jsonl", remaining)

    def test_recent_segments_not_pruned(self):
        import time

        now = time.time()
        self._write_segment("seg_recent.jsonl", 100, now - 60)
        _append(self.directory)
        logs = _logs_dir(self.directory)
        remaining = [n for n in os.listdir(str(logs)) if n.startswith(segments._PREFIX)]
        self.assertIn("seg_recent.jsonl", remaining)

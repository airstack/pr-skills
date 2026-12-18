"""Context propagation and failure isolation without a filesystem dependency."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from aos.observe import trace


class TraceTest(unittest.TestCase):
    def setUp(self):
        self.rows = []

        def start(call, root, operation, *, native=False):
            call.trace_id = trace._id(16)
            call.root_id = trace._id(8)
            call.alias = "12345678"
            call.root = root
            call.store = self
            call.levels = {}

        self.enterContext(patch.object(trace.Invocation, "start", start))

    def write(self, rows):
        self.rows.extend(rows)

    def close(self):
        pass

    def test_concurrent_scopes_restore_and_do_not_leak(self):
        barrier = Barrier(2)

        def run(name):
            with trace.span(name, kind="client") as child:
                barrier.wait(timeout=3)
                trace.event("observed", count=3, password="private")
                child.set(http_status=200, outcome="success")
                return trace.traceparent()

        with ThreadPoolExecutor(2) as pool:
            with trace.invocation(".", "pr.create") as call, trace.span("pr.ready"):
                parent = trace.traceparent()
                futures = [trace.submit(pool, run, n) for n in ("one", "two")]
                contexts = [f.result() for f in futures]
                self.assertEqual(trace.traceparent(), parent)
                self.assertEqual(len(set(contexts)), 2)
                self.assertTrue(all(call.trace_id.hex() in c for c in contexts))
            self.assertIsNone(pool.submit(trace.traceparent).result())
        self.assertIsNone(trace.alias())
        children = [
            r
            for r in self.rows
            if r["type"] == "span" and r["kind"] == 1 and r["duration_us"] is not None
        ]
        self.assertEqual(len(children), 2)
        for row in children:
            self.assertEqual(row["parent_span_id"].hex(), parent.split("-")[2])
            self.assertEqual(row["attributes"]["http_status"], 200)
        self.assertEqual(
            {r["span_id"] for r in self.rows if r.get("name") == "observed"},
            {r["span_id"] for r in children},
        )
        self.assertNotIn("private", str(self.rows))

    def test_cycle_has_distinct_trace_link(self):
        with trace.invocation(".", "watch") as call:
            with trace.cycle():
                self.assertNotIn(call.trace_id.hex(), trace.traceparent())
            self.assertIn(call.trace_id.hex(), trace.traceparent())
        link = next(r for r in self.rows if r.get("name") == "watch.parent")
        self.assertEqual(link["attributes"]["linked_trace"], call.trace_id.hex())

    def test_telemetry_errors_do_not_replace_caller_exception(self):
        with (
            patch.object(self, "write", side_effect=OSError),
            self.assertRaisesRegex(ValueError, "business"),
            trace.invocation(".", "pr.merge"),
            trace.span("submit"),
        ):
            trace.heartbeat()
            raise ValueError("business")
        self.assertIsNone(trace.alias())

    def test_capture_failure_preserves_exit(self):
        with (
            patch.object(trace.Invocation, "start", side_effect=OSError),
            self.assertRaises(SystemExit) as raised,
            trace.invocation(".", "pr.review"),
            trace.span("work"),
        ):
            self.assertIsNone(trace.alias())
            raise SystemExit(17)
        self.assertEqual(raised.exception.code, 17)


class AliasTest(unittest.TestCase):
    def test_alias_matches_padded_urlsafe_base64(self):
        import base64
        import os

        for size in (1, 15, 16, 17, 32):
            for value in (os.urandom(size), b"\xfb\xff\xbe" * size):
                self.assertEqual(
                    trace._alias(value), base64.urlsafe_b64encode(value).decode()
                )

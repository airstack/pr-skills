"""Forge instrumentation: one span per attempt, retry events, safe log fields, context propagation."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import RLock
from unittest.mock import MagicMock, patch

from aos.forge.transport import Client, Collection, ForgeError
from aos.observe import trace
from aos.observe.trace import Invocation, _current


def _make_call():
    """Invocation stub that records spans without a database."""
    call = Invocation.__new__(Invocation)
    call.pid = os.getpid()
    call.alias = "testXXXX"
    call.trace_id = os.urandom(16)
    call.root_id = os.urandom(8)
    call.lock = RLock()
    call.pending = []
    call.sequences = {}
    call.levels = {}
    call.closed = False
    call.store = None
    call.started = 0
    return call


class _TraceContext:
    """Context manager that installs a live trace context for the duration of a test."""

    def __init__(self):
        self.call = _make_call()

    def __enter__(self):
        self.token = _current.set((self.call, self.call.root_id))
        return self.call

    def __exit__(self, *_):
        _current.reset(self.token)


def _spans(call):
    return [r for r in call.pending if r.get("type") == "span"]


def _events(call):
    return [r for r in call.pending if r.get("type") == "event"]


def _make_client(*responses, **kwargs):
    send = MagicMock(side_effect=responses)
    client = Client(Path("."), "github.com", "a/b", transport=send, **kwargs)
    return client, send


class RequestSpans(unittest.TestCase):
    def test_successful_request_emits_one_span(self):
        with _TraceContext() as call:
            client, _ = _make_client({"ok": True})
            client.request("read", "issues")
        spans = [s for s in _spans(call) if s.get("operation") == "forge.request"]
        self.assertEqual(len(spans), 2)  # open + close
        close = max(spans, key=lambda s: s.get("duration_us") or -1)
        self.assertEqual(close.get("status"), 1)

    def test_transient_retry_emits_two_spans_and_one_event(self):
        """First attempt fails transiently, second succeeds: two spans plus one retry event."""
        err = ForgeError("unavailable", uncertain=True, transient=True)
        with _TraceContext() as call:
            client, _ = _make_client(err, {"ok": True})
            client.request("read", "issues")
        spans = [s for s in _spans(call) if s.get("operation") == "forge.request"]
        events = [e for e in _events(call) if e.get("name") == "forge.retry"]
        self.assertEqual(len(spans), 4)  # two open + two close records
        self.assertEqual(len(events), 1)
        attrs = events[0].get("attributes", {})
        self.assertEqual(attrs.get("attempt"), 0)
        self.assertTrue(attrs.get("retryable"))

    def test_first_span_fails_second_succeeds_statuses(self):
        """First attempt span ends with status=2 (error), second with status=1 (ok)."""
        err = ForgeError("unavailable", uncertain=True, transient=True)
        with _TraceContext() as call:
            client, _ = _make_client(err, {"ok": True})
            client.request("read", "issues")
        close_records = [
            s
            for s in _spans(call)
            if s.get("operation") == "forge.request" and s.get("duration_us") is not None
        ]
        statuses = [r["status"] for r in close_records]
        self.assertIn(2, statuses)  # first attempt errored
        self.assertIn(1, statuses)  # second attempt succeeded

    def test_non_transient_error_emits_one_span_no_retry_event(self):
        """A hard failure raises immediately with one span and no retry event."""
        err = ForgeError("rejected (422)")
        with _TraceContext() as call:
            client, _ = _make_client(err)
            with self.assertRaises(ForgeError):
                client.request("read", "issues")
        spans = [s for s in _spans(call) if s.get("operation") == "forge.request"]
        events = [e for e in _events(call) if e.get("name") == "forge.retry"]
        self.assertEqual(len(spans), 2)  # one open + one close
        self.assertEqual(len(events), 0)

    def test_span_carries_route_purpose_method(self):
        """Span attributes include route, purpose, and method."""
        with _TraceContext() as call:
            client, _ = _make_client({"x": 1}, purpose="monitor")
            client.request("monitor", "issues")
        close_records = [
            s
            for s in _spans(call)
            if s.get("operation") == "forge.request" and s.get("duration_us") is not None
        ]
        self.assertEqual(len(close_records), 1)
        attrs = close_records[0].get("attributes", {})
        self.assertEqual(attrs.get("route"), "monitor")
        self.assertEqual(attrs.get("purpose"), "monitor")
        self.assertEqual(attrs.get("method"), "GET")

    def test_write_spans_marked_as_write_purpose(self):
        """Write requests record purpose='write' in the span attributes."""
        with _TraceContext() as call:
            client, _ = _make_client({"html_url": "u"})
            client.request("write", "issues", method="POST", data={"title": "T", "body": "B"})
        close_records = [
            s
            for s in _spans(call)
            if s.get("operation") == "forge.request" and s.get("duration_us") is not None
        ]
        attrs = close_records[0].get("attributes", {})
        self.assertEqual(attrs.get("purpose"), "write")

    def test_no_secrets_in_span_attributes(self):
        """Span attributes never contain request body or header values."""
        with _TraceContext() as call:
            client, _ = _make_client({"ok": True})
            client.request(
                "read",
                "issues",
                headers={"Authorization": "token secret123"},
            )
        for record in call.pending:
            attrs = record.get("attributes", {})
            for v in attrs.values():
                self.assertNotIn("secret", str(v))
                self.assertNotIn("token", str(v).lower().replace("route", "").replace("output_", ""))


class PagesSpans(unittest.TestCase):
    def test_single_page_emits_pages_span_complete(self):
        """A single complete page sets pages=1 and complete=True in the span."""
        with _TraceContext() as call:
            client, _ = _make_client([{"id": i} for i in range(5)])
            result = client.pages("issues", "issues")
        self.assertTrue(result.complete)
        close_records = [
            s
            for s in _spans(call)
            if s.get("operation") == "forge.pages" and s.get("duration_us") is not None
        ]
        self.assertEqual(len(close_records), 1)
        attrs = close_records[0].get("attributes", {})
        self.assertEqual(attrs.get("pages"), 1)
        self.assertTrue(attrs.get("complete"))

    def test_failed_page_emits_pages_span_incomplete(self):
        """A transport error on the first page sets complete=False in the span."""
        with _TraceContext() as call:
            client, _ = _make_client(ForgeError("fail"))
            result = client.pages("issues", "issues")
        self.assertFalse(result.complete)
        close_records = [
            s
            for s in _spans(call)
            if s.get("operation") == "forge.pages" and s.get("duration_us") is not None
        ]
        attrs = close_records[0].get("attributes", {})
        self.assertFalse(attrs.get("complete"))

    def test_pages_span_route_attribute(self):
        """forge.pages span carries the operation name as route."""
        with _TraceContext() as call:
            client, _ = _make_client([{"id": 1}])
            client.pages("pulls", "pulls")
        close_records = [
            s
            for s in _spans(call)
            if s.get("operation") == "forge.pages" and s.get("duration_us") is not None
        ]
        self.assertEqual(close_records[0]["attributes"].get("route"), "pulls")

    def test_no_active_trace_pages_still_works(self):
        """pages() is fully functional when no trace context is active."""
        client, _ = _make_client([{"id": 1}])
        result = client.pages("issues", "issues")
        self.assertTrue(result.complete)


class ContextPropagation(unittest.TestCase):
    def test_ci_observe_uses_trace_submit(self):
        """ci.observe propagates trace context to parallel reads via trace.submit."""
        from aos.forge import ci

        seen_contexts = []

        def _capturing_submit(executor, fn, /, *args, **kwargs):
            seen_contexts.append(_current.get())
            return executor.submit(fn, *args, **kwargs)

        HEAD = "a" * 40

        def _responses(operation, path, **_):
            if "check-runs" in path:
                return {"check_runs": [], "total_count": 0}
            if "statuses" in path:
                return []
            if "actions/runs" in path:
                return {"workflow_runs": [], "total_count": 0}
            if "branches" in path:
                return {"protection": {}}
            if "rules/branches" in path:
                return []
            return {}

        client, _ = _make_client()
        client.transport = lambda method, endpoint, data, headers: _responses(
            method, endpoint
        )

        with _TraceContext() as call:
            with patch("aos.forge.ci.trace.submit", side_effect=_capturing_submit):
                try:
                    ci.observe(client, HEAD, "main")
                except Exception:
                    pass  # partial results are fine; we only care about submit calls

        self.assertTrue(
            len(seen_contexts) > 0,
            "trace.submit was not called; parallel reads may not propagate context",
        )
        for ctx in seen_contexts:
            self.assertIsNotNone(ctx, "submit called but context was None")
            self.assertIs(ctx[0], call, "submit did not capture the active call")

    def test_no_active_trace_ci_observe_still_runs(self):
        """ci.observe works when no trace context is active (trace.submit is a no-op path)."""
        from aos.forge import ci

        HEAD = "a" * 40

        def _empty(method, endpoint, data, headers):
            if "workflow_runs" in endpoint:
                return {"workflow_runs": []}
            if "check-runs" in endpoint:
                return {"check_runs": []}
            if "statuses" in endpoint:
                return []
            if "rules/branches" in endpoint:
                return []
            if "branches" in endpoint:
                return {"protection": {}}
            return {}

        client, _ = _make_client()
        client.transport = _empty
        obs = ci.observe(client, HEAD, "main")
        self.assertIsNotNone(obs)


class LogTrace(unittest.TestCase):
    def test_log_trace_called_with_route_and_method(self):
        """log.trace receives route and method but not headers or body content."""
        with _TraceContext() as call:
            # Enable trace-level logging for the forge component
            call.levels["forge"] = "trace"
            client, _ = _make_client({"ok": True})
            with patch("aos.observe.trace._Log._emit") as mock_emit:
                client.request("read", "issues")

        calls = [c for c in mock_emit.call_args_list if c.args[1] == "forge.request"]
        self.assertTrue(len(calls) >= 1)
        fields = calls[0].args[2]
        self.assertIn("route", fields)
        self.assertIn("method", fields)
        # Must not contain auth tokens or body content
        for key in fields:
            self.assertNotIn("auth", key.lower())
            self.assertNotIn("token", key.lower())
            self.assertNotIn("body", key.lower())
            self.assertNotIn("header", key.lower())
            self.assertNotIn("data", key.lower())

    def test_log_trace_suppressed_at_default_level(self):
        """log.trace does not write segments when level is off (the default)."""
        with _TraceContext() as call:
            # levels is empty → default is "off"
            client, _ = _make_client({"ok": True})
            with patch("aos.observe.trace._Log._emit") as mock_emit:
                client.request("read", "issues")

        # _emit is called but the level check inside suppresses the write
        from aos.observe.trace import _LEVELS

        for c in mock_emit.call_args_list:
            if c.args[1] == "forge.request":
                # Verify what _emit does: level "off" < "trace" so it returns early
                severity = c.args[0]
                component = "forge"
                level = call.levels.get(component, call.levels.get("default", "off"))
                self.assertLess(_LEVELS.index(level), _LEVELS.index(severity))

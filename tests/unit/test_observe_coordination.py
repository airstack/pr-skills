"""Verify coordination instrumentation calls the aos.observe facade correctly."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from aos.plugins.scoped import board, evidence, landing, scheduler
from aos.plugins.scoped import report_cache as rc
from aos.plugins.scoped.decisions import prepare
from aos.plugins.scoped.test_provider import publish

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _pull(pr=1, **fields):
    base = {
        "pr": pr,
        "head": "abc",
        "target": "main",
        "paths": [],
        "ready_at": 0,
        "updated": 0,
        "draft": False,
        "conflict": False,
        "findings": [],
        "signoff": True,
        "tests": "passed",
        "openings": {},
    }
    return base | fields


def _decision(action, **fields):
    return prepare(dict(action=action, **fields), [], 0, "setter")


# ---------------------------------------------------------------------------
# watch
# ---------------------------------------------------------------------------


class WatchObservation(unittest.TestCase):
    def _invoke(self, view_side_effect, *, timeout=0, pr=None, cycle_calls=None):
        import os
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from click.testing import CliRunner

        from aos.forge.facts import Repository
        from aos.plugins.scoped import mail, watch
        from aos.plugins.scoped.runtime import compose

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", root], check=True)
            api = SimpleNamespace(
                client=SimpleNamespace(root=root),
                repository=Repository("example.org", "id", "org/repo", "main"),
            )
            with (
                patch.object(mail, "forge", return_value=api),
                patch.object(watch, "forge", return_value=api),
                patch.object(watch, "_snapshot", side_effect=view_side_effect),
                patch.dict(os.environ, AOS_SESSION_ID="", AOS_PUBLIC_AGENT="agent"),
                patch.object(watch, "time") as clk,
                patch("aos.observe.trace.cycle") as mock_cycle,
                patch("aos.observe.trace.heartbeat") as mock_heartbeat,
                patch("aos.observe.trace.event") as mock_event,
            ):
                now = [1000.0]
                clk.time.side_effect = clk.monotonic.side_effect = lambda: now[0]
                clk.sleep.side_effect = lambda s: now.__setitem__(0, now[0] + s)
                mock_cycle.return_value.__enter__ = lambda s: None
                mock_cycle.return_value.__exit__ = MagicMock(return_value=False)

                cli = compose(root, watch.ACTIONS, loader=lambda *_: None)
                args = ["--json", "watch", "--timeout", str(timeout)]
                if pr is not None:
                    args.extend(["--pr", str(pr)])
                result = CliRunner().invoke(cli, args)
                self.assertEqual(result.exit_code, 0, result.output)
                return mock_cycle, mock_heartbeat, mock_event

    def test_cycle_called_once_on_immediate_wake(self):
        item = {"id": "x", "summary": "s", "next": "n", "priority": 1}
        views = [{"attention": [item]}]
        mock_cycle, mock_heartbeat, _ = self._invoke(views)
        self.assertEqual(mock_cycle.call_count, 1)
        mock_heartbeat.assert_called_once()

    def test_cycle_called_per_iteration_on_timeout(self):
        views = [{"attention": []}, {"attention": []}, {"attention": []}]
        mock_cycle, mock_heartbeat, _ = self._invoke(views, timeout=2)
        self.assertGreaterEqual(mock_cycle.call_count, 1)
        self.assertGreaterEqual(mock_heartbeat.call_count, 1)

    def test_wake_event_emitted_when_new_items_appear(self):
        item = {"id": "wake", "summary": "s", "next": "n", "priority": 1}
        views = [{"attention": [item]}]
        _, _, mock_event = self._invoke(views)
        names = [c.args[0] for c in mock_event.call_args_list]
        self.assertIn("watch.wake", names)
        wake_call = next(
            c for c in mock_event.call_args_list if c.args[0] == "watch.wake"
        )
        self.assertEqual(wake_call.kwargs.get("count"), 1)

    def test_suppressed_event_emitted_for_already_seen_items(self):
        import json
        import os
        import shlex
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from click.testing import CliRunner

        from aos.forge.facts import Repository
        from aos.plugins.scoped import mail, watch
        from aos.plugins.scoped.runtime import compose

        item = {"id": "seen-item", "summary": "s", "next": "n", "priority": 1}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", root], check=True)
            api = SimpleNamespace(
                client=SimpleNamespace(root=root),
                repository=Repository("example.org", "id", "org/repo", "main"),
            )
            with (
                patch.object(mail, "forge", return_value=api),
                patch.object(watch, "forge", return_value=api),
                patch.object(watch, "_snapshot", return_value={"attention": [item]}),
                patch.dict(os.environ, AOS_SESSION_ID="", AOS_PUBLIC_AGENT="agent"),
                patch.object(watch, "time") as clk,
                patch("aos.observe.trace.cycle") as mock_cycle,
                patch("aos.observe.trace.heartbeat"),
                patch("aos.observe.trace.event") as mock_event,
            ):
                now = [1000.0]
                clk.time.side_effect = clk.monotonic.side_effect = lambda: now[0]
                clk.sleep.side_effect = lambda s: now.__setitem__(0, now[0] + s)
                mock_cycle.return_value.__enter__ = lambda s: None
                mock_cycle.return_value.__exit__ = MagicMock(return_value=False)

                cli = compose(root, watch.ACTIONS, loader=lambda *_: None)
                # First call: item appears in page, continuation cursor recorded in next
                r1 = CliRunner().invoke(cli, ["--json", "watch", "--timeout", "0"])
                self.assertEqual(r1.exit_code, 0, r1.output)
                next_args = shlex.split(json.loads(r1.output)["data"]["next"])[1:]
                mock_event.reset_mock()
                # Second call with --after cursor: item is in seen, suppressed
                r2 = CliRunner().invoke(cli, ["--json", *next_args])
                self.assertEqual(r2.exit_code, 0, r2.output)
                names = [c.args[0] for c in mock_event.call_args_list]
                self.assertIn("watch.suppressed", names)


# ---------------------------------------------------------------------------
# board
# ---------------------------------------------------------------------------


class BoardObservation(unittest.TestCase):
    def _api(self):
        from aos.forge.facts import Repository

        api = MagicMock()
        api.repository.id = "org/repo"
        api.client.host = "example.org"
        api.client.repo = "org/repo"
        api.client.root = "/tmp"
        api.repository = Repository("example.org", "org/repo", "org/repo", "main")
        return api

    def test_committed_event_on_successful_append(self):
        api = self._api()
        outcome = SimpleNamespace(
            state="observed", reason=None, inspection="url", identity="https://gh/1"
        )
        api.comment.return_value = outcome
        api.comments.return_value = SimpleNamespace(items=[], complete=True)
        with (
            patch.object(board, "_config", return_value=("org/repo", 42)),
            patch.object(
                board,
                "_issue",
                return_value=SimpleNamespace(
                    number=42, body=board._BOARD + "\n", url="u"
                ),
            ),
            patch.object(board, "_cache") as mock_cache,
            patch("aos.observe.trace.event") as mock_event,
        ):
            mock_cache.return_value.routing.return_value = None
            mock_cache.return_value.save_routing.return_value = True
            mock_cache.return_value.save_receipt.return_value = True

            # Provide a minimal valid record
            with patch.object(board, "decisions") as mock_decisions:
                mock_decisions.validate.side_effect = lambda r: r
                mock_decisions.replay.return_value = {
                    "records": [],
                    "conflicts": [],
                    "complete": True,
                }
                mock_decisions.prepare.return_value = {
                    "id": "abc123",
                    "action": "defer",
                    "subject": "pr:1",
                    "pr": 1,
                    "until": 9999999999,
                    "scope": "pr",
                    "at": 1000,
                    "setter": "agent",
                }
                mock_decisions.encode.return_value = "encoded"

                board.append(api, {"action": "defer", "pr": 1})

            names = [c.args[0] for c in mock_event.call_args_list]
            self.assertIn("board.committed", names)


# ---------------------------------------------------------------------------
# report_cache
# ---------------------------------------------------------------------------


class ReportCacheObservation(unittest.TestCase):
    def test_busy_event_emitted_when_concurrent_refresh(self):

        api = MagicMock()
        busy_lease = SimpleNamespace(
            state="busy",
            previous=SimpleNamespace(
                facts={
                    "observed": 999,
                    "complete": True,
                    "warnings": [],
                    "merged": [],
                    "board": {"records": []},
                    "rows": [],
                    "labels": {},
                }
            ),
        )
        with (
            patch.object(rc.mail, "cache_for") as mock_cache_for,
            patch("aos.observe.trace.event") as mock_event,
        ):
            mock_cache = MagicMock()
            mock_cache.begin_refresh.return_value = busy_lease
            mock_cache.observation.return_value = None
            mock_cache.error = None
            mock_cache_for.return_value = mock_cache

            rc.collect(api)

            names = [c.args[0] for c in mock_event.call_args_list]
            self.assertIn("report_cache.busy", names)

    def test_hit_event_emitted_on_cache_hit(self):
        api = MagicMock()
        cached_facts = {
            "observed": 999,
            "complete": True,
            "warnings": [],
            "merged": [],
            "board": {"records": []},
            "rows": [],
            "labels": {},
        }
        cached_lease = SimpleNamespace(
            state="cached",
            previous=SimpleNamespace(facts=cached_facts),
        )
        with (
            patch.object(rc.mail, "cache_for") as mock_cache_for,
            patch("aos.observe.trace.event") as mock_event,
        ):
            mock_cache = MagicMock()
            mock_cache.begin_refresh.return_value = cached_lease
            mock_cache.error = None
            mock_cache_for.return_value = mock_cache

            rc.collect(api)

            names = [c.args[0] for c in mock_event.call_args_list]
            self.assertIn("report_cache.hit", names)


# ---------------------------------------------------------------------------
# landing
# ---------------------------------------------------------------------------


class LandingObservation(unittest.TestCase):
    def _row(self):
        return {
            "pr": 7,
            "head": "abc",
            "target": "main",
            "repo": "org/app",
            "paths": [],
            "ready_at": 0,
            "draft": False,
            "assignments": {"landing": "agent"},
            "availability": {"agent": "available"},
            "queue": None,
            "draining": False,
        }

    def test_queue_event_recorded_on_enqueue(self):
        api = MagicMock()
        with (
            patch.object(landing.board, "append") as mock_append,
            patch.object(landing.board, "snapshot") as mock_snap,
            patch("aos.observe.trace.event") as mock_event,
        ):
            mock_append.return_value = {
                "recorded": True,
                "handoff": {
                    "id": "x",
                    "subject": "pr:7",
                    "action": "queue",
                    "scope": "pr",
                    "pr": 7,
                    "head": "abc",
                    "target": "main",
                    "repo": "org/app",
                    "method": "merge",
                    "auto": True,
                    "owner": "agent",
                },
                "warnings": [],
            }
            mock_snap.return_value = {
                "complete": True,
                "records": [
                    {
                        "id": "x",
                        "subject": "pr:7",
                        "action": "queue",
                        "scope": "pr",
                        "pr": 7,
                        "head": "abc",
                        "target": "main",
                        "repo": "org/app",
                        "method": "merge",
                        "auto": True,
                        "owner": "agent",
                    }
                ],
                "warnings": [],
            }
            with patch.object(
                landing.actor, "__call__", return_value={"agent": "agent"}
            ):
                landing.enqueue(
                    api,
                    {
                        "pr": 7,
                        "repo": "org/app",
                        "head": "abc",
                        "target": "main",
                        "method": "merge",
                    },
                    self._row(),
                    auto=True,
                    warnings=[],
                )

            names = [c.args[0] for c in mock_event.call_args_list]
            self.assertIn("landing.queue", names)

    def test_dequeue_event_recorded_on_consume(self):
        api = MagicMock()
        with (
            patch.object(landing.board, "append") as mock_append,
            patch.object(landing.board, "snapshot") as mock_snap,
            patch("aos.observe.trace.event") as mock_event,
        ):
            mock_append.return_value = {
                "recorded": True,
                "handoff": {
                    "id": "y",
                    "subject": "pr:7",
                    "action": "dequeue",
                    "scope": "pr",
                },
                "warnings": [],
            }
            mock_snap.return_value = {
                "complete": True,
                "records": [
                    {"id": "y", "subject": "pr:7", "action": "dequeue", "scope": "pr"}
                ],
                "warnings": [],
            }

            landing.consume(api, {"pr": 7, "id": "x"}, warnings=[])

            names = [c.args[0] for c in mock_event.call_args_list]
            self.assertIn("landing.dequeue", names)


# ---------------------------------------------------------------------------
# scheduler
# ---------------------------------------------------------------------------


class SchedulerObservation(unittest.TestCase):
    def test_queue_position_event_for_auto_queued_pr(self):
        HEAD = "a" * 40
        # Build a raw queue record dict (bypassing prepare/validate)
        queue_record = {
            "id": "queueid1",
            "action": "queue",
            "scope": "pr",
            "subject": "pr:3",
            "pr": 3,
            "repo": "org/app",
            "head": HEAD,
            "target": "main",
            "method": "merge",
            "auto": True,
            "owner": "agent",
            "setter": "agent",
            "at": 0,
            "prior": None,
        }
        row = _pull(
            pr=3,
            head=HEAD,
            target="main",
            repo="org/app",
            availability={"agent": "available"},
        )
        with (
            patch("aos.observe.trace.event") as mock_event,
            patch.object(landing, "executor", return_value="agent"),
        ):
            scheduler.schedule([row], [queue_record], now=0)

        names = [c.args[0] for c in mock_event.call_args_list]
        self.assertIn("scheduler.queue_position", names)


# ---------------------------------------------------------------------------
# broker
# ---------------------------------------------------------------------------


class BrokerObservation(unittest.TestCase):
    def test_broker_result_event_on_publish(self):
        from aos.plugins.scoped.broker import _report

        api = MagicMock()
        pr = SimpleNamespace(
            number=5, head="a" * 40, repository=SimpleNamespace(name="org/app")
        )
        records = [
            {
                "head": "a" * 40,
                "suite": "unit",
                "run": "run-1",
                "attempt": 1,
                "started": "2026-12-18T10:00:00Z",
                "completed": "2026-12-18T10:05:00Z",
                "result": "passed",
                "environment": "remote",
            }
        ]
        with (
            patch("aos.plugins.scoped.broker._evidence") as mock_ev_module,
            patch("aos.observe.trace.event") as mock_event,
        ):
            mock_ev = MagicMock()
            mock_ev_module.return_value = mock_ev
            mock_ev.publish.return_value = {"state": "observed", "detail": "url"}

            _report(api, pr, records, [], "a" * 40, ())

            names = [c.args[0] for c in mock_event.call_args_list]
            self.assertIn("broker.result", names)
            result_call = next(
                c for c in mock_event.call_args_list if c.args[0] == "broker.result"
            )
            self.assertEqual(result_call.kwargs.get("result"), "committed")


# ---------------------------------------------------------------------------
# evidence
# ---------------------------------------------------------------------------


class EvidenceObservation(unittest.TestCase):
    def test_evidence_state_event_emitted_on_summary(self):
        api = MagicMock()
        pr = SimpleNamespace(
            number=10,
            head="a" * 40,
            base="b" * 40,
            target="main",
            repository=SimpleNamespace(name="org/app"),
        )
        with (
            patch.object(evidence, "_hosted", return_value=(None, False)),
            patch("aos.observe.trace.event") as mock_event,
        ):
            evidence.summary(api, pr, [], source="hosted")

        names = [c.args[0] for c in mock_event.call_args_list]
        self.assertIn("evidence.state", names)


# ---------------------------------------------------------------------------
# test_provider
# ---------------------------------------------------------------------------


class TestProviderObservation(unittest.TestCase):
    def test_publish_event_on_success(self):
        api = MagicMock()
        api.viewer.return_value = "viewer"
        api.comments.return_value = SimpleNamespace(items=[], complete=True)
        api.comment.return_value = SimpleNamespace(
            id=1, body="", url="u", author="viewer", updated="2026-12-18T10:00:00Z"
        )
        pr = SimpleNamespace(
            number=20,
            head="a" * 40,
            base="b" * 40,
            repository=SimpleNamespace(name="org/app"),
        )
        records = [
            {
                "head": "a" * 40,
                "suite": "unit",
                "run": "run-1",
                "attempt": 1,
                "started": "2026-12-18T10:00:00Z",
                "completed": "2026-12-18T10:05:00Z",
                "result": "passed",
                "provider": "test-broker",
                "repo": "org/app",
                "pr": 20,
                "v": "2",
            }
        ]
        with (
            patch("aos.plugins.scoped.test_provider.trusted", return_value={}),
            patch(
                "aos.plugins.scoped.test_provider.actor", return_value={"agent": "a"}
            ),
            patch("aos.plugins.scoped.test_provider.fields", return_value={}),
            patch("aos.observe.trace.event") as mock_event,
        ):
            publish(api, pr, "test-broker", records)

        names = [c.args[0] for c in mock_event.call_args_list]
        self.assertIn("test_provider.publish", names)

    def test_publish_event_on_failure(self):
        api = MagicMock()
        api.viewer.return_value = None  # causes ValueError
        pr = SimpleNamespace(
            number=21,
            head="a" * 40,
            base="b" * 40,
            repository=SimpleNamespace(name="org/app"),
        )
        with (
            patch("aos.observe.trace.event") as mock_event,
        ):
            result = publish(api, pr, "test-broker", [{"head": "a" * 40}])

        self.assertEqual(result["state"], "unknown")
        names = [c.args[0] for c in mock_event.call_args_list]
        self.assertIn("test_provider.publish", names)
        failure_call = next(
            c for c in mock_event.call_args_list if c.args[0] == "test_provider.publish"
        )
        self.assertEqual(failure_call.kwargs.get("result"), "unknown")

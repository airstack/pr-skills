"""Bounded waits and escalation use separate clocks."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from aos.core.contracts import WatchRequest
from aos.core.watcher.config import settings
from aos.core.watcher.server import Watcher
from aos.plugins.inbox import watch_page
from tests.integration import test_supervision


class Batch(unittest.TestCase):
    setUp = test_supervision.Supervision.setUp
    bind = test_supervision.Supervision.bind
    at = test_supervision.Supervision.at
    ok = test_supervision.Supervision.ok
    tick = test_supervision.Supervision.tick

    def mail(self, name, priority):
        self.ok(
            self.d,
            "inbox.send",
            target="r",
            message=name,
            subject="job",
            priority=priority,
        )

    def test_urgent_flush_and_read(self):
        watcher = Watcher(self.r.store, watch_page)
        req = WatchRequest(1, "wait", "@self", 600, self.r.caller, 10, 300)
        self.enterContext(patch("aos.core.watcher.server.time_ns", self.time))
        self.mail("later", "low")
        self.at(1)
        self.mail("soon", "normal")
        self.assertIsNone(watcher.batch(req))
        self.at(2)
        self.mail("now", "urgent")
        batch = watcher.batch(req)
        self.assertEqual(
            [i["message"] for i in batch["inbox"]["items"]], ["now", "soon", "later"]
        )
        for name in ("now", "soon", "later"):
            self.ok(self.r, "inbox.read", message=name)
        self.ok(self.r, "inbox.ack", messages=["now", "soon", "later"])
        self.assertIsNone(watcher.batch(req, True))

    def test_batch_non_mail_with_exact_tokens(self):
        for name in ("one", "two"):
            self.ok(
                self.d,
                "inbox.send",
                target="r",
                message=name,
                subject="job",
                notify_ack=True,
            )
            self.ok(self.r, "inbox.read", message=name)
            self.ok(self.r, "inbox.ack", messages=[name])
        watcher = Watcher(self.d.store, watch_page)
        req = WatchRequest(1, "wait", "@self", 600, self.d.caller, 10, 300)
        batch = watcher.batch(req)
        self.assertEqual(len(batch["other_hints"]), 1)
        command = batch["ack_command"].split()
        self.assertEqual(command[4], "--also")
        from contextlib import nullcontext

        from click.testing import CliRunner

        from aos.plugins.watch.commands.ack import ack

        workspace = Mock(history=False)
        workspace.authority.return_value = nullcontext(self.d)
        with patch("aos.plugins.watch.commands.ack.emit"):
            for _ in range(2):
                result = CliRunner().invoke(
                    ack, command[3:], obj=workspace, catch_exceptions=False
                )
                self.assertEqual(result.exit_code, 0, result.output)
        self.assertIsNone(watcher.batch(req))

    def test_lane_overflow_preserves_unread_mail(self):
        from uuid import uuid4

        from aos.core.api import encode
        from aos.core.types import Notification

        self.ok(
            self.d,
            "inbox.send",
            target="c",
            message="urgent",
            subject="job",
            priority="urgent",
        )
        store = self.c.store
        with store.db as db:
            for i in range(18):
                scope = "seat/c" if i % 2 else "lane/ops"
                key = f"wake/test/{i}"
                signal = Notification("test", f"subject/{i}", uuid4(), key)
                db.execute(
                    "INSERT INTO fact(key,body) VALUES(?,?)", (key, encode(signal))
                )
                db.execute(
                    "INSERT INTO pending VALUES(?,?,?)", (uuid4().bytes, key, scope)
                )
        watcher = Watcher(store, watch_page)
        req = WatchRequest(1, "wait", "@self", 600, self.c.caller, 10, 300)
        for count in (16, 2):
            batch = watcher.batch(req)
            self.assertEqual(batch["inbox"]["urgent"], 1)
            tokens = batch["ack_command"].split()[3::2]
            self.assertEqual(len(tokens), count)
            for token in tokens:
                self.ok(self.c, "watch.ack", delivery=token)
        batch = watcher.batch(req, True)
        self.assertNotIn("ack_command", batch)
        self.assertEqual(batch["inbox"]["urgent"], 1)

    def test_low_grace(self):
        self.mail("later", "low")
        context = self.op._context

        def managed(state):
            ctx = context(state)
            ctx.watch_root = self.root / ".git" / "aos"
            return ctx

        self.enterContext(patch.object(self.op, "_context", managed))
        for second in (120, 300, 419):
            self.assertEqual(self.tick(second)["overdue"], 0)
        self.assertEqual(self.tick(420)["overdue"], 1)
        token = self.o.store.wait("@self", self.o.caller).id
        self.o.store.ack("seat/o", token, self.o.caller)
        self.tick(800)
        self.assertIsNone(self.o.store.wait("@self", self.o.caller))

    def test_degraded(self):
        watcher = Watcher(self.r.store)
        watcher.sources = Mock()
        watcher.sources.status.return_value = {"board": {"state": "degraded"}}
        req = WatchRequest(1, "wait", fallback_after=5)
        with patch("aos.core.watcher.server.monotonic", side_effect=[0, 4, 5]):
            self.assertIsNone(watcher.degraded_source(req, 1))
            self.assertIsNone(watcher.degraded_source(req, 1))
            self.assertEqual(watcher.degraded_source(req, 1)["source"], "board")

    def test_rc7_retry(self):
        from aos.core.api import Refused
        from aos.core.registry import digest
        from aos.plugins.inbox import Send, _LegacySend, send

        ctx = Mock()
        ctx.actor.seat = "d"
        old = _LegacySend("r", "subject", "mail")
        ctx.get.return_value = {"state": "current", "intent": digest(["d", old])}
        with patch("aos.plugins.inbox.authorized"):
            self.assertEqual(
                send(ctx, Send("r", "subject", "mail")), {"message": "mail"}
            )
            for changes in ({"priority": "urgent"}, {"body": "edit"}):
                with self.assertRaisesRegex(Refused, "message_exists"):
                    send(ctx, Send("r", "subject", "mail", **changes))
        ctx.put.assert_not_called()

    def test_enabled_service_outlives_override(self):
        import os

        from aos.worker import sources

        with (
            patch.dict(os.environ, AOS_TEMPORARY_WATCH="1"),
            patch("aos.core.watcher.config.settings") as config,
            patch("aos.sdk.connect", side_effect=RuntimeError("stop")),
        ):
            for enabled in (False, True):
                config.return_value.enabled = enabled
                with self.assertRaisesRegex(RuntimeError, "stop"):
                    sources(self.root, 1)
                self.assertEqual("AOS_TEMPORARY_WATCH" in os.environ, not enabled)

    def test_config(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        config = home / ".aos-pr-skills/config"
        config.mkdir(parents=True)
        (config / "config.json").write_text(
            json.dumps(
                {
                    "watch": {
                        "unified": True,
                        "timeout": 40,
                        "batch": {"normal": 1, "low": 30},
                    }
                }
            )
        )
        local = config / "config.local.json"
        local.write_text(json.dumps({"watch": {"timeout": 20, "batch": {"low": 3}}}))
        cfg = settings(home / ".git/aos")
        self.assertEqual(
            (cfg.enabled, cfg.timeout, cfg.normal, cfg.low), (True, 20, 1, 3)
        )
        local.write_text('{"watch":{"timeout":true}}')
        with self.assertRaises(ValueError):
            settings(home / ".git/aos")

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

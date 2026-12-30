"""Interleavings between CLI handlers, background drains and the hub."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from aos.core import uid
from aos.host.projects import save
from aos.net import read, wire
from aos.net.ledger import Ledger, key
from aos.net.link import Link, drop
from aos.net.queue import agent
from aos.net.worker import Worker
from tests.test_serve_state import call


class LinkCases(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.machine = dict(id=uid(), name="north")
        save(self.root/"link.json", self.machine | dict(url="http://127.0.0.1", projects=["p7"], hub="hub"))
        save(self.root/"token", self.machine["id"]+"."+"ab"*32)
        self.link = Link(self.root)
        self.link.remote = Mock(generation=1)
        self.link.contact(dict(time=time.time()))
        self.queue = self.link.queue
        self.context = dict(seat="s1", uuid="db", epoch=1, seq=1)
        self.send = call(queueable=True)
        self.queue.remember(self.send, dict(context=self.context))
        self.done = dict(state="done", exit=0, out="", err="")

    def test_flush_rereads_after_online_send(self):
        scanned, resume = threading.Event(), threading.Event()
        self.entered = threading.Event()
        real = self.queue.items

        def stale_scan():
            snapshot = real()
            scanned.set()
            self.assertTrue(resume.wait(5))
            return snapshot

        def ready(timeout):
            self.entered.set()
            self.assertTrue(scanned.wait(5))
            return True

        request = self.link.remote.request
        request.side_effect = lambda *a, sending=None, **kw: self.cut(sending) if sending else (200, self.done)
        with ThreadPoolExecutor(2) as pool, patch.object(self.link.ready, "wait", ready):
            with patch.object(self.queue, "items", side_effect=[[]]):
                future = pool.submit(self.link.send, call("pr merge"), "write", None)
                self.assertTrue(self.entered.wait(5))
            with patch.object(self.queue, "items", stale_scan):
                drain = pool.submit(self.link.flush)
                self.assertEqual(future.result(5)["error"], "UNCERTAIN")
                resume.set()
                drain.result(5)
        self.assertEqual(request.call_args.args[1]["action"], "resolve")
        self.assertEqual(next(iter(read(self.root/"results.json").values()))["state"], "done")

    @staticmethod
    def cut(sending):
        sending()
        raise ConnectionError

    def test_uncertain_write_blocks_later_mail(self):
        item, _ = self.queue.begin(call("pr merge"), self.link.info)
        self.queue.store(item | dict(sent=True))
        later, blocked = self.queue.begin(self.send, self.link.info)
        self.assertTrue(blocked)
        self.link.remote.request.return_value = 200, dict(state="running")
        self.link.flush()
        self.link.remote.request.assert_called_once()
        self.assertTrue(self.queue.path(later).exists())
        self.link.remote.request.return_value = 200, self.done
        self.link.flush()
        self.assertFalse(self.queue.items())

    def test_drop_releases_lock_during_resolve(self):
        item, _ = self.queue.begin(self.send, self.link.info)
        self.queue.store(item | dict(sent=True))
        def resolve(*args):
            import fcntl
            with (self.root/"queue.lock").open() as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return 200, dict(state="refused")
        with patch("aos.net.link.query", resolve):
            drop(self.root, item["queue"])
        self.assertFalse(self.queue.items())

    def test_claim_age_decides_context_and_cancel_cannot_refuse_write(self):
        now = self.link.clock()
        ledger = Ledger(self.root, lambda: now)
        for age in (30, 30.01):
            item = self.send | dict(id=uid(), context=self.context, created=now-age, deadline=now+100)
            ident = key(self.machine["id"], item["id"])
            ledger.reserve(self.machine["id"], item, "write", dict(commands=8))
            self.assertEqual(ledger.status(ident, action="cancel")["state"], "reserved")
            row = ledger.claim(ident)
            self.assertEqual(bool(Worker(self.machine, item, row["age"]).context), age > 30)

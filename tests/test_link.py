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
from aos.net import read
from aos.net.ledger import Ledger, key
from aos.net.link import Link, drop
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

    def test_signed_restart_and_generation_retry_the_same_operation(self):
        replies = iter([(503, dict(error="restarting")), (409, dict(error="generation")),
                        (202, dict(state="reserved")), (202, dict(state="running")),
                        (409, dict(error="generation")), (200, self.done)])
        sent = []

        def request(path, data, *, sending=None, **kw):
            if sending:
                sending()
            sent.append((path, data.copy()))
            return next(replies)

        self.link.remote.request.side_effect = request
        with patch.object(self.link.ready, "wait", return_value=True):
            self.assertEqual(self.link.send(self.send, "write", None)["state"], "done")
        self.assertEqual(sent[:4], [sent[0]]*4)
        self.assertEqual(sent[4], sent[5])
        self.assertEqual(sent[4][1]["action"], "poll")

    def test_role_timeout_and_reconnect(self):
        from io import StringIO
        from aos.net import spoke

        now = [0]
        errors = StringIO()
        def exchange(item, mode, progress):
            if not now[0]:
                progress(900)
                now[0] += 700
                return dict(state="refused")
            self.assertAlmostEqual(float(item["words"][-1]), 900-now[0])
            if now[0] < 700.5:
                return dict(error="STATE_BUSY")
            progress(199.5)
            self.assertIn("Link restored.", errors.getvalue())
            return self.done

        with patch.object(spoke, "exchange", exchange), patch("sys.stderr", errors):
            self.assertEqual(spoke.wait(call("inbox --wait"), None, lambda: now[0],
                                        lambda delay: now.__setitem__(0, now[0]+delay)), self.done)
        from aos.core import Failure
        with patch.object(spoke, "exchange", return_value=dict(error="UNAVAILABLE")) as request, patch("sys.stderr", errors):
            with self.assertRaises(Failure):
                spoke.wait(call("inbox --wait"), 0)
            request.assert_called_once()

    def test_evidence_selects_heads_and_bounds_unknown_head(self):
        from aos.net import encode, spoke
        from aos.plugins import test_broker
        a, b = "a"*40, "b"*40
        layers = dict(project=dict(boards={"main": dict(repo="r")}))
        rows = [dict(repo="r", startedAt=str(i), head=head, data="x"*130000)
                for i, head in enumerate((a, b, b, b))]
        with patch.object(test_broker, "history", return_value=rows), patch.object(test_broker, "head_tree", return_value=b):
            self.assertEqual(spoke.broker(layers, object(), a)["rows"], rows[:1])
            recent = spoke.broker(layers, object(), None)
            self.assertEqual(recent["rows"], rows[:1:-1])
            self.assertLess(len(encode(recent)), 256 << 10)

    def test_latest_poll_owns_job(self):
        from aos.net.jobs import Jobs
        jobs = Jobs()
        machine = self.machine | dict(generation=1)
        stop = threading.Event()
        jobs.receive(machine, [], 1)
        with ThreadPoolExecutor(2) as pool:
            stale = pool.submit(jobs.poll, machine, 1, stop)
            jobs.receive(machine, [], 2)
            request = dict(op="thread_send", id=uid(), timeout=2)
            answer = pool.submit(jobs.submit, machine, request)
            self.assertIsNone(stale.result(2))
            self.assertEqual(jobs.poll(machine, 2, stop)["id"], request["id"])
            jobs.receive(machine, [dict(id=request["id"], status=200, body={})])
            self.assertEqual(answer.result(2), (200, {}))

    def test_retired_send_stays_uncertain_after_restart(self):
        from aos.net.jobs import Runner
        runner = Runner(self.root)
        runner.sends = {str(i): 1 for i in range(4096)}
        self.assertTrue(runner.reserve("new", 1))
        self.assertEqual(read(runner.path), {"new": 1})
        self.assertFalse(Runner(self.root).reserve("23", 1))

    def test_previous_wait_poll_has_an_end(self):
        from aos.net.queue import agent
        item = call("inbox --wait", created=time.time())
        save(self.root/("wait-"+agent(item)), dict(id=uid(), created=time.time()))
        with patch("aos.net.link.query", return_value=(202, dict(state="running"))) as query, \
                patch("aos.net.link.wire.disconnected", return_value=False), \
                patch("aos.net.link.time.monotonic", side_effect=[0, 10, 31]):
            with self.assertRaises(ConnectionError):
                self.link.cancellable(item, Mock(), Mock())
        self.assertEqual(query.call_count, 2)

    def test_unseen_notice_survives_a_day_then_leaves_time_for_status(self):
        from aos.net import DAY
        item, _ = self.queue.begin(self.send, self.link.info)
        self.queue.finish(item, dict(state="refused"), report=True)
        path = self.root/"results.json"
        now = time.time()
        with patch("aos.net.queue.time.time", return_value=now+2*DAY):
            self.assertEqual(len(self.queue.notices(self.send)), 1)
            self.assertFalse(self.queue.notices(self.send))
            self.assertIn(item["queue"], read(path))
        with patch("aos.net.queue.time.time", return_value=now+4*DAY):
            self.queue.notices(self.send)
            self.assertFalse(read(path))

    def test_write_window_is_bounded_by_upload_size(self):
        now = time.time()
        ledger = Ledger(self.root, lambda: now)
        item, _ = self.queue.begin(call(body="x"*300000), self.link.info)
        self.assertAlmostEqual(item["deadline"]-item["created"], 50)
        item.update(deadline=now+1000)
        ledger.reserve(self.machine["id"], item, "write", dict(commands=8))
        now += 51
        self.assertIsNone(ledger.claim(key(self.machine["id"], item["id"])))

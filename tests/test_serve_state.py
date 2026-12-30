"""Protocol and crash boundaries with a controlled clock."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aos.core import Failure, claims, uid
from aos.host.cli import installed_commands, parse
from aos.host.projects import save
from aos.net import DAY, command, pack, wire
from aos.net.jobs import Runner
from aos.net.ledger import Ledger, key
from aos.net.queue import Queue, queued
from aos.net.worker import Worker, context, recover
from tests.base import Case


def call(path="inbox send", **extra):
    return dict(id=uid(), project="p7", path=path, words=path.split(), instance=dict(process=claims.identity()),
                flags=dict(json=False, operator=False, override=False, dry_run=False), **extra)


class Calls(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = time.time()
        self.ledger = Ledger(self.root, lambda: self.now)
        self.machine = uid()
        self.call = call(created=self.now, deadline=self.now+30)
        self.ident = key(self.machine, self.call["id"])
        self.result = dict(exit=0, out=pack(b"saved page\n"), err="")

    def reserve(self, request=None, mode="write"):
        return self.ledger.reserve(self.machine, request or self.call, mode, dict(commands=8, waits=32))

    def test_claim_and_restart(self):
        self.assertEqual(self.reserve(), "reserved")
        self.ledger = Ledger(self.root, lambda: self.now)
        with ThreadPoolExecutor(2) as pool:
            winners = list(pool.map(self.ledger.claim, [self.ident]*2))
        self.assertEqual(sum(bool(row) for row in winners), 1)
        self.assertEqual(self.reserve(), "running")
        with self.assertRaises(ValueError):
            self.reserve(self.call | dict(body="different"))
        save(self.ledger.results/self.ident, self.result)
        with patch.object(claims, "gone", return_value=True):
            self.ledger.sweep()
        self.assertEqual(self.reserve(), "done")
        self.assertEqual(self.ledger.status(self.ident, action="ack")["state"], "done")
        self.now += 601
        self.ledger.sweep()
        self.assertEqual(self.reserve(), "expired")
        self.now += 31*DAY
        self.ledger.sweep()
        self.assertEqual(self.reserve(), "unknown")

    def test_lost_and_cancel(self):
        self.reserve()
        self.ledger.claim(self.ident)
        self.now += 61
        with patch.object(Ledger, "stop") as stop:
            self.ledger.sweep()
            stop.assert_not_called()
        with patch.object(claims, "gone", return_value=True):
            self.assertEqual(self.ledger.status(self.ident)["state"], "lost")
        self.assertEqual(self.reserve(), "lost")
        wait = call("inbox --wait", created=self.now, deadline=self.now+30)
        self.reserve(wait, "wait")
        ident = key(self.machine, wait["id"])
        self.ledger.claim(ident)
        self.now += 61
        with patch.object(Ledger, "stop") as stop:
            self.ledger.sweep()
            stop.assert_called_once()
        with patch.object(claims, "gone", return_value=True):
            self.assertEqual(self.ledger.status(ident)["state"], "cancelled")

    def test_page(self):
        self.call.update(path="inbox", words=["inbox"])
        self.reserve()
        self.ledger.claim(self.ident)
        self.ledger.finish(self.ident, self.result)
        another = self.call | dict(id=uid())
        self.reserve(another)
        ident = key(self.machine, another["id"])
        page = self.ledger.page(self.ledger.claim(ident))
        self.assertIn("recovered", __import__("base64").b64decode(recover(*page, True)["out"]).decode())
        self.ledger.finish(ident, recover(*page, False))
        self.ledger.status(ident, action="ack")
        self.now += DAY
        self.ledger.sweep()
        self.assertEqual(self.ledger.status(self.ident)["state"], "expired")

    def test_late(self):
        self.assertEqual(self.ledger.status(self.ident, created=self.now)["state"], "refused")
        self.assertEqual(self.reserve(), "refused")
        item = self.call | dict(id=uid())
        self.reserve(item)
        self.now += 31
        self.assertFalse(self.ledger.claim(key(self.machine, item["id"])))
        self.assertEqual(self.reserve(item), "refused")
        self.assertEqual(self.reserve(item | dict(id=uid())), "refused")

    def test_invalid_command_and_file(self):
        commands = installed_commands()
        for path in ("gh", "git", "serve", "link", "read", "doctor", "setup", "t3", "events export", "seat trace",
                     "project init", "fixture send"):
            with self.assertRaises(ValueError):
                command(commands, call(path))
        for words in (["memory", "write", "foo", "--body-file=/secret"],
                      ["inbox", "ask", "@a", "Hi", "--body-file", "/secret"]):
            path, args = parse(commands, words)
            with self.assertRaises(Failure):
                Worker(dict(id=self.machine, name="north"), self.call).validate(commands, path, args)
        for host in ("192.168.1.1", "0.0.0.0", "8.8.8.8"):
            with self.assertRaises(ValueError):
                wire.address(host)

    def test_queue(self):
        record = dict(hub="hub", name="north")
        save(self.root/"link.json", record)
        queue = Queue(self.root)
        item = self.call | dict(queueable=True)
        queue.remember(item, dict(context=dict(uuid="one", seat="s1", epoch=1, seq=2)))
        queue.remember(item, dict(context=dict(uuid="one", seat="s1", epoch=1, seq=1)))
        first, blocked = queue.begin(item, {})
        self.assertFalse(blocked)
        self.assertEqual(first["context"]["seq"], 2)
        self.assertIn("Not delivered", queued(record, {}, first)["message"])
        first["sent"] = True
        queue.store(first)
        queue = Queue(self.root)
        duplicate, blocked = queue.begin(item | dict(id=uid()), {})
        self.assertTrue(blocked)
        self.assertIn("Not confirmed", queued(record, {}, duplicate)["message"])
        second, blocked = queue.begin(item | dict(id=uid(), body="new"), {})
        self.assertTrue(blocked)
        self.assertEqual(queue.items(), [first, second])
        with self.assertRaises(Failure):
            queue.begin(item | dict(queueable=False), {})
        self.assertTrue(queue.expired(first | dict(mono=first["mono"]-DAY)))
        self.assertTrue(queue.expired(first | dict(boot="old", wall=time.time()+2)))
        queue.finish(first, dict(state="lost"), report=True)
        self.assertTrue(queue.notices(item))
        self.assertFalse(queue.notices(item))
        with patch.object(queue, "items", return_value=[second]*200), self.assertRaises(Failure):
            queue.begin(item | dict(body="full"), {})

    def test_jobs(self):
        from unittest.mock import Mock
        transport = Mock(spec=["thread_status", "thread_list", "thread_send"])
        transport.thread_status.return_value = dict(pendingRequestCount=1)
        transport.thread_list.return_value = []
        transport.thread_send.side_effect = TimeoutError
        job = dict(id=uid(), generation=1, execution=2, op="thread_send", args=["thread", "hello"])
        runner = Runner(self.root, transport)
        for op in ("thread_list", "thread_status"):
            self.assertEqual(runner.run(job | dict(op=op, args=["x"]), 1, 2)[0], 200)
        self.assertEqual(runner.run(job, 0, 2)[0], 503)
        self.assertEqual(runner.run(job, 1, 0)[0], 503)
        self.assertEqual(runner.run(job, 1, 1)[0], 409)
        self.assertEqual(Runner(self.root, transport).run(job, 1, 1)[0], 409)
        transport.thread_send.assert_called_once()


class Guard(Case):
    def test_claim_execution_and_restore(self):
        from types import SimpleNamespace
        machine = dict(id=uid(), name="north")
        worker = Worker(machine, call("board complete"))
        self.db.execute("INSERT INTO executions(id,seat,generation,instance) VALUES(1,'a',1,?)", (worker.instance.key,))
        self.db.execute("UPDATE seats SET execution=1 WHERE id='a'")
        self.db.execute("INSERT INTO assignments(id,status,event,claimant) VALUES('a1','claimed','e1','a')")
        worker.context = context(self.db, worker.instance)
        request = SimpleNamespace(event=("assignment.done", "a1"))
        worker.guard(self.db, "board complete", request)
        for sql in ("UPDATE assignments SET event='e2'", "UPDATE assignments SET status='done'",
                    "UPDATE assignments SET claimant='b'", "UPDATE project SET epoch=epoch+1",
                    "UPDATE project SET database_uuid='restored'", "UPDATE seats SET execution=NULL"):
            with self.subTest(sql=sql):
                self.db.execute("SAVEPOINT guard")
                self.db.execute(sql)
                with self.assertRaises(Failure):
                    worker.guard(self.db, "board complete", request)
                self.db.execute("ROLLBACK TO guard")

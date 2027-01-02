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

    def test_partial_list_is_not_reported_as_refused(self):
        save(self.root/"link.json", dict(hub="hub", name="north"))
        for answer, text in ((dict(partial=True), "partly sent"), ({}, "refused")):
            queue = Queue(self.root)
            item = self.call | dict(queueable=True, id=uid(), body=text)
            queue.remember(item, dict(context=dict(uuid="one", seat="s1", epoch=1, seq=2)))
            item, _ = queue.begin(item, {})
            ident = key(self.machine, item["id"])
            self.reserve(item)
            self.ledger.claim(ident)
            self.ledger.finish(ident, self.result | dict(exit=75, **answer))
            queue.finish(item, self.ledger.status(ident), report=True)
            line, = queue.notices(item)
            self.assertIn(f" · {text} · ", line)

    def test_restart_during_write_and_wait(self):
        import subprocess
        import sys
        from aos.net.hub import Hub

        hub = Hub(self.root)
        children = []
        for mode in ("wait", "write"):
            item = self.call | dict(id=uid())
            self.reserve(item, mode)
            ident = key(self.machine, item["id"])
            child = subprocess.Popen([sys.executable, "-I", "-c", "import signal; signal.pause()"])
            children.append((child, ident))
            self.addCleanup(child.wait, 3)
            self.addCleanup(child.kill)
            with patch.object(claims, "identity", return_value=claims.identity(child.pid)):
                self.ledger.claim(ident)
        hub.restart()
        waiter, writer = children
        waiter[0].wait(timeout=4)
        self.assertEqual(self.ledger.status(waiter[1])["state"], "cancelled")
        self.assertIsNone(writer[0].poll())
        writer[0].kill()
        writer[0].wait(timeout=4)
        self.assertEqual(self.ledger.status(writer[1])["state"], "lost")

    def test_idle_bind_retry(self):
        from aos.net import hub
        from unittest.mock import Mock

        instance = hub.Hub(self.root)
        stop = instance.stopping
        bind = Mock(side_effect=[OSError, "127.0.0.1"])
        local, tcp = Mock(), Mock()
        tcp.server_address = ("127.0.0.1", 1234)
        allowed = [[], [dict(projects=["p7"])], [dict(projects=["p7"])], []]
        with (patch.object(hub, "Hub", return_value=instance),
              patch("aos.integrations.t3.fallback.environment", return_value=None),
              patch.object(hub.machines, "records", side_effect=[dict(enumerate(rows)) for rows in allowed]),
              patch.object(stop, "is_set", side_effect=[False]*4+[True]),
              patch.object(stop, "wait"), patch.object(wire, "start", side_effect=[local, tcp]),
              patch.object(wire, "Local"), patch.object(wire, "TCP") as listener):
            hub.run(self.root, bind)
        self.assertEqual(bind.call_count, 2)
        listener.assert_called_once_with("127.0.0.1", 7317, instance)
        tcp.server_close.assert_called_once()

    def test_limits_and_queue_answers(self):
        self.reserve()
        with self.assertRaises(Failure):
            self.ledger.reserve(self.machine, self.call | dict(id=uid()), "write", dict(commands=1))
        self.ledger.claim(self.ident)
        self.ledger.finish(self.ident, self.result)
        with patch("aos.net.ledger.CAPACITY", 1):
            with self.assertRaises(Failure):
                self.reserve(self.call | dict(id=uid()))
            self.ledger.status(self.ident, action="ack")
            self.reserve(self.call | dict(id=uid()))
        self.assertEqual(self.ledger.status(self.ident)["state"], "expired")
        save(self.root/"link.json", dict(name="north", hub="hub"))
        queue = Queue(self.root)
        item, _ = queue.begin(self.call, {})
        queue.answered(item, self.result)
        self.assertTrue(Queue(self.root).items()[0]["answered"])
        queue.received(item["id"])
        self.assertEqual(queue.items(), [])

    def test_public_parent(self):
        import aos
        from types import SimpleNamespace
        from aos.plugins.coordination import prepare
        from aos.sdk import Request

        opts = SimpleNamespace(address="m1", public=False, local=False)
        snapshot = SimpleNamespace(message=lambda *_: dict(topic="board:main", visibility="public pr:1"))
        with patch.object(aos, "remote", SimpleNamespace(context={"seat":"s1"})):
            with self.assertRaisesRegex(Failure, "REJECTED"):
                prepare("inbox reply", opts, Request(), snapshot, dict(project=dict(board="main")), "s1")

    def test_agent_identity_needs_a_real_process(self):
        good = call()
        Worker(dict(id=self.machine, name="north"), good)
        for process in ("", " /pid:[1]/1/1", good["instance"]["process"] + "x"):
            with self.subTest(process=process), self.assertRaises(ValueError):
                Worker(dict(id=self.machine, name="north"), good | dict(instance=dict(process=process)))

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

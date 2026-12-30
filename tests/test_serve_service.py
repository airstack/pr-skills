"""Loopback admission and service lifecycle without systemd or real launchers."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import StringIO
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import aos
from aos.core import machines, uid
from aos.host.projects import save
from aos.net import hub, manage, wire
from aos.net.ledger import Ledger, key
from aos.observe.log import Invocation
from tests.test_serve_state import call


class Service(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))/"serve"/"series"
        self.root.mkdir(parents=True)
        self.ident = uid()
        self.secret = "ab"*32

    def allow(self):
        machines.write(self.root, self.ident, name="north", projects=["p7"], generation=1, boot="5b0e5b0e-0000-4000-8000-000000000001")
        save(self.root/self.ident, dict(secret=self.secret, hub="hub", source="127.0.0.1"))
        machines.write_server(self.root)
        return hub.Hub(self.root)

    def test_wait_logging_preserves_worker_signal(self):
        for level in ("debug", "trace"):
            worker = Mock()
            log = Mock(mode="wait", level=level, started=0)
            previous = signal.signal(signal.SIGTERM, worker.cancel)
            try:
                with patch.object(aos, "remote", worker):
                    Invocation.start_wait(log, None)
                    self.assertIs(signal.getsignal(signal.SIGTERM), worker.cancel)
            finally:
                signal.signal(signal.SIGTERM, previous)

    def test_disable_cancels_reads_and_waits_only_after_stop(self):
        ledger = Ledger(self.root)
        for mode in ("read", "wait", "write"):
            item = call(created=time.time(), deadline=time.time()+30)
            ledger.reserve(self.ident, item, mode, dict(commands=8, waits=32))
            ledger.claim(key(self.ident, item["id"]))
        stopped = []
        with patch.object(manage, "directory", return_value=self.root), patch.object(os, "umask"), \
                patch.object(manage, "install", side_effect=lambda *args: stopped.append(args)), \
                patch.object(Ledger, "stop") as stop:
            stop.side_effect = lambda row: self.assertEqual(stopped, [("serve", self.root, False)])
            manage.command(["serve", "disable"], False)
            self.assertCountEqual([a.args[0]["mode"] for a in stop.call_args_list], ["wait", "read"])

    def test_saved_port_weight_and_gh_settings(self):
        service = self.allow()
        save(self.root/"settings.json", dict(port=7400))
        save(self.root/"projects.json", dict(p7=str(self.root)))
        env = dict(GH_HOST="example.test", GH_CONFIG_DIR="/test gh", XDG_CONFIG_HOME="/test config")
        with patch.dict(os.environ, env | dict(AIRSTACK_AOS_HOME=str(self.root.parents[1]))), \
                patch.object(manage, "directory", return_value=self.root), patch.object(manage, "checks", return_value=[]), \
                patch.object(hub.subprocess, "Popen") as launch:
            result, _ = manage.command(["serve", "enable"], True)
            self.assertEqual(result["port"], 7400)
            self.assertIn("CPUWeight=10", result["unit"])
            service.launch(dict(id=self.ident, name="north"), call(), uid())
            for k, v in env.items():
                self.assertIn(f'Environment="{k}={v}"', result["unit"])
                self.assertEqual(launch.call_args.kwargs["env"][k], v)

    def administer(self, home, *words, dry=False):
        """Run a service command for one AOS home. Return its systemctl calls."""
        with patch.dict(os.environ, AIRSTACK_AOS_HOME=str(home), XDG_CONFIG_HOME=str(self.root.parents[1]/"config")), \
                patch.object(os, "umask"), patch.object(manage, "checks", return_value=[]), \
                patch.object(manage.subprocess, "run", return_value=Mock(returncode=0)) as run:
            manage.command(list(words), dry)
            return [call.args[0][2] for call in run.call_args_list]

    def test_another_home_keeps_its_service(self):
        real, trial = self.root.parents[1]/"real", self.root.parents[1]/"trial"
        unit = self.root.parents[1]/"config/systemd/user"/f"aos-serve-{manage.SERIES}.service"
        self.assertEqual(self.administer(real, "serve", "enable"), ["daemon-reload", "enable", "restart"])
        text = unit.read_text()
        for words, dry in ((("serve", "enable"), True), (("serve", "enable"), False), (("serve", "disable"), False)):
            with self.subTest(words=words, dry=dry), self.assertRaisesRegex(ValueError, "belongs to another AOS home"):
                self.administer(trial, *words, dry=dry)
            self.assertEqual(unit.read_text(), text)
        self.assertEqual(self.administer(real, "serve", "enable"), ["daemon-reload", "enable", "restart"])
        self.assertEqual(self.administer(real, "serve", "disable"), ["disable", "daemon-reload"])
        self.assertFalse(unit.exists())
        self.assertEqual(self.administer(trial, "serve", "disable"), [])

    def test_enable_needs_a_selected_release_with_the_service(self):
        from aos.host import installation

        home = self.root.parents[1]/"home"
        with patch.object(aos, "VERSION", "0.10.37"):
            for chosen, text in ((None, "none is selected"), ("0.10.36", "0.10.36 has no aos serve")):
                with patch.object(installation, "selected", return_value=chosen), \
                        self.subTest(chosen=chosen), self.assertRaisesRegex(ValueError, text):
                    self.administer(home, "serve", "enable")
            self.assertFalse((home/"serve"/manage.SERIES/"settings.json").exists())
            with patch.object(installation, "selected", return_value="0.10.37"):
                self.assertIn("restart", self.administer(home, "serve", "enable"))

    def test_enable_refuses_a_home_too_long_for_a_socket(self):
        tail = len(os.fsencode(f"/serve/{manage.SERIES}/serve.sock"))
        base = str(self.root.parents[1]) + "/"
        fits = base + "h" * (manage.SOCKET_BYTES - tail - len(os.fsencode(base)))
        with self.assertRaisesRegex(ValueError, "too long for a socket"):
            self.administer(fits + "h", "serve", "enable")
        # The path of `link.sock` is two bytes shorter: folder and file.
        with patch.object(manage, "link", return_value={}):
            words = "link", "enable", "http://127.0.0.1:1", "--token", "-"
            with self.assertRaisesRegex(ValueError, "too long for a socket"):
                self.administer(fits + "hhh", *words)
            self.assertIn("restart", self.administer(fits + "hh", *words))
        self.assertIn("restart", self.administer(fits, "serve", "enable"))
        with closing(socket.socket(socket.AF_UNIX)) as server:
            server.bind(f"{fits}/serve/{manage.SERIES}/serve.sock")

    def test_busy_sweep_recovers(self):
        service = self.allow()
        connect = sqlite3.connect
        with closing(connect(self.root/"calls.sqlite")) as db, patch("sys.stderr", new_callable=StringIO) as log:
            db.execute("BEGIN IMMEDIATE")
            with patch.object(sqlite3, "connect", side_effect=lambda path, **kw: connect(path, timeout=0)):
                service.sweep()
                self.assertEqual(len(log.getvalue().splitlines()), 1)
                self.assertIn("locked", log.getvalue())
                db.rollback()
                service.sweep()
                self.assertEqual(len(log.getvalue().splitlines()), 1)
            self.assertIn("created_at", {row[1] for row in db.execute("PRAGMA index_list(calls)")})

    def test_update_uses_launcher_and_clears_stale_address(self):
        save(self.root/"address.json", ["127.0.0.1", 7400])
        host = Mock()
        with patch.object(aos, "VERSION", "installed"), patch("aos.host.installation.selected", return_value="new"), \
                patch.object(os, "execv") as replace:
            hub.run(self.root, host)
            launcher = str(self.root/"aos")
            replace.assert_called_once_with(launcher, [launcher, "serve", "run"])
            host.assert_not_called()
            self.assertFalse((self.root/"address.json").exists())

    def test_real_exec_reaps_cancelled_wait_and_lost_write(self):
        launcher = self.root/"aos"
        launcher.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import os, select, signal, sys
from aos.net.hub import Hub

hub = Hub(Path(sys.argv[0]).parent)
assert len(hub.adopted) == 2
for pid in hub.adopted:
    os.kill(pid, signal.SIGCONT)
    poll = select.poll()
    poll.register(os.pidfd_open(pid), select.POLLIN)
    assert poll.poll(5000)
# Both children are still zombies when the ledger checks for results.
for row in hub.ledger.active():
    state = hub.ledger.status(row["id"])["state"]
    assert state == ("cancelled" if row["mode"] == "wait" else "lost"), state
assert not hub.ledger.active()
children = hub.adopted.copy()
hub.sweep()
for pid in children:
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        continue
    raise AssertionError("unreaped worker")
""")
        launcher.chmod(0o700)
        script = """
import os, signal, subprocess, sys, time
from pathlib import Path
from unittest.mock import patch
from aos.net import hub
from aos.core import claims, uid
from aos.net.ledger import key
from tests.test_serve_state import call

root = Path(sys.argv[1])
server = hub.Hub(root)
children = []
for mode in ("wait", "write"):
    item = call(created=time.time(), deadline=time.time()+30)
    machine = uid()
    server.ledger.reserve(machine, item, mode, server.settings)
    child = subprocess.Popen([sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGSTOP)"])
    children.append(child)
    pid = child.pid
    assert os.WIFSTOPPED(os.waitpid(pid, os.WUNTRACED)[1])
    server.children.add(pid)
    with patch.object(claims, "identity", return_value=claims.identity(pid)):
        server.ledger.claim(key(machine, item["id"]))
with patch.object(hub, "Hub", return_value=server), patch.object(hub.aos, "VERSION", "old"), patch("aos.host.installation.selected", return_value="new"):
    hub.run(root)
"""
        subprocess.run([sys.executable, "-c", script, self.root], check=True, timeout=20,
                       env=dict(os.environ, PYTHONPATH=str(Path.cwd()), AIRSTACK_AOS_HOME=str(self.root.parents[1])))

    def test_bind_conflict_address_change_and_recovery(self):
        service = self.allow()
        with closing(socket.socket()) as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            service.settings["port"] = busy.getsockname()[1]
            save(self.root/"address.json", ["127.0.0.1", 7317])
            self.assertIsNone(hub.listen(service, None, lambda: "127.0.0.1"))
            state = manage.status("serve", self.root)
            self.assertTrue(state["bind_error"])
            self.assertIsNone(state["address"])
        service.settings["port"] = 0
        server = hub.listen(service, None, lambda: "127.0.0.1")
        try:
            self.assertIsNone(manage.status("serve", self.root)["bind_error"])
            lookup = Mock(side_effect=subprocess.TimeoutExpired("tailscale", 3))
            self.assertIs(hub.listen(service, server, lookup), server)
            with closing(socket.create_connection(server.server_address, timeout=2)):
                self.assertEqual(manage.status("serve", self.root)["address"], list(server.server_address))
            old = server
            server = hub.listen(service, server, lambda: "127.0.0.2")
            self.assertEqual(old.fileno(), -1)
            self.assertEqual(manage.status("serve", self.root)["address"][0], "127.0.0.2")
        finally:
            server.shutdown()
            server.server_close()

    def client(self, service):
        server = wire.start(wire.TCP("127.0.0.1", 0, service))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        remote = wire.Remote("http://127.0.0.1:"+str(server.server_address[1]), self.ident+"."+self.secret)
        remote.generation = 1
        self.addCleanup(remote.close)
        return server, remote

    def test_admission_under_load(self):
        service = self.allow()
        server, remote = self.client(service)
        gate = server.gate
        for i in range(2, 6):
            source = "127.0.0."+str(i)
            for _ in range(4):
                self.assertTrue(gate.acquire(source, False))
            self.assertFalse(gate.acquire(source, False))
        self.assertFalse(gate.acquire("127.0.0.9", False))
        arrived = threading.Event()
        real = service.handle

        def handle(*args):
            arrived.set()
            return real(*args)

        with patch.object(service, "handle", handle), ThreadPoolExecutor(1) as pool:
            with service.lock:
                reply = pool.submit(remote.request, "/v1/hello")
                self.assertTrue(arrived.wait(3))
                self.assertEqual(gate.counts["127.0.0.1"], 0)
            self.assertEqual(reply.result(3)[0], 200)
        remote.close()
        slots = server.signed[self.ident]
        for _ in range(64):
            self.assertTrue(slots.acquire(timeout=1))
        with self.assertRaises(ConnectionError):
            remote.request("/v1/hello")
        slots.release()
        self.assertEqual(remote.request("/v1/hello")[0], 200)

    def test_known_source_can_wait_for_a_slot(self):
        gate = wire.Admission()
        for _ in range(16):
            self.assertTrue(gate.acquire("known", True))
        waiting = threading.Event()
        wait = gate.changed.wait

        def signal_wait(timeout):
            waiting.set()
            return wait(timeout)

        with patch.object(gate.changed, "wait", signal_wait), ThreadPoolExecutor(1) as pool:
            admission = pool.submit(gate.acquire, "known", True)
            self.assertTrue(waiting.wait(2))
            gate.release("known", True)
            self.assertTrue(admission.result(2))

    def test_machine_fields_are_bounded(self):
        service = self.allow()
        _, remote = self.client(service)
        _, challenge = remote.request("/v1/hello")
        for value in ([], "x"*129):
            self.assertEqual(remote.request("/v1/hello", dict(challenge=challenge["challenge"],
                                                              boot="5b0e5b0e-0000-4000-8000-000000000001", environment=value))[0], 400)
        for gone in ("a", [123], ["x"*129], ["a"]*513):
            self.assertEqual(remote.request("/v1/link", dict(gone=gone, seq=1, results=[]))[0], 400)
        with patch.object(service.jobs, "poll", return_value=None):
            for seq in range(1, 6):
                gone = [f"5b0e5b0e-0000-4000-8000-000000000001/pid:[1]/{i}/{seq}" for i in range(512)]
                self.assertEqual(remote.request("/v1/link", dict(gone=gone, seq=seq, results=[]))[0], 200)
        record = machines.read(self.root, self.ident)
        self.assertEqual(len(record["gone"]), 2048)
        self.assertEqual(record["gone"][-512:], gone)

    def test_heartbeat_exchanges_threads_receipts_and_voids(self):
        from aos.net import read
        from aos.net.link import Link

        service = self.allow()
        server, _ = self.client(service)
        service.environment = "hub-env"
        threads = {"@lead-1": ["home", 3]}
        machines.write_threads(self.root, "p7", threads)
        spoke = self.root.parents[1]/"link"/"series"
        spoke.mkdir(parents=True)
        save(spoke/"link.json", dict(id=self.ident, name="north", projects=["p7"], hub="hub",
                                     url="http://127.0.0.1:"+str(server.server_address[1])))
        save(spoke/"token", self.ident+"."+self.secret)
        link = Link(spoke)
        self.addCleanup(link.remote.close)
        link.remote.generation = 1
        link.contact(dict(time=time.time()))
        void = dict(project="p7", label="north-q7", to="@lead-1")
        save(spoke/"voids.json", [void])
        item = call(created=time.time(), deadline=time.time()+30)
        ident = key(self.ident, item["id"])
        service.ledger.reserve(self.ident, item, "write", service.settings)
        service.ledger.claim(ident)
        service.ledger.finish(ident, dict(exit=0, out="", err=""))
        link.queue.received(item["id"])
        with patch.object(service.jobs, "poll", return_value=None):
            link.heartbeat()
        self.assertEqual(read(spoke/"hub.json"), dict(environment="hub-env", threads=dict(p7=threads),
                                                         generation=link.remote.generation))
        self.assertEqual(machines.read(self.root, self.ident)["voids"][0]["label"], "north-q7")
        self.assertEqual(read(spoke/"voids.json"), [])
        self.assertEqual(link.queue.receipts(), [])
        with service.ledger.write() as db:
            self.assertIsNotNone(db.execute("SELECT confirmed FROM calls WHERE id=?", (ident,)).fetchone()[0])

    def test_pending_wait_uses_completion_event(self):
        service = self.allow()
        clock = [0]
        done = service.workers["wait"] = Mock()

        def tick(seconds):
            clock[0] += seconds
            return clock[0] >= 4

        done.wait.side_effect = tick
        with patch.object(wire, "disconnected", return_value=False), patch.object(time, "monotonic", lambda: clock[0]), \
                patch.object(service.ledger, "status", side_effect=[dict(state="running"), dict(state="done")]) as status:
            self.assertEqual(service.answer(Mock(command="GET"), "wait")[0], 200)
            self.assertEqual(clock[0], 4)
            self.assertEqual(status.call_count, 2)

    def test_old_generation_answer_after_new_hello(self):
        from aos.net.link import Link

        service = self.allow()
        server, remote = self.client(service)
        save(self.root/"link.json", dict(id=self.ident, name="north", projects=["p7"], hub="hub",
                                         url="http://127.0.0.1:"+str(server.server_address[1])))
        save(self.root/"token", self.ident+"."+self.secret)
        link = Link(self.root)
        link.remote = remote
        link.contact(dict(time=time.time()))
        paused, resume = threading.Event(), threading.Event()
        real = service.handle

        def delay(handler, machine, data):
            if handler.path == "/v1/calls":
                if handler.headers["Generation"] == "1":
                    paused.set()
                    self.assertTrue(resume.wait(5))
                else:
                    return 200, dict(state="done", exit=0)
            return real(handler, machine, data)

        with patch.object(service, "handle", delay), patch("aos.integrations.t3.fallback.environment", return_value=None), \
                ThreadPoolExecutor(1) as pool:
            write = pool.submit(link.send, call("pr merge"), "write", None)
            try:
                self.assertTrue(paused.wait(5))
                link.hello()
                resume.set()
                self.assertEqual(write.result(5)["state"], "done")
                self.assertTrue(link.ready.is_set())
            finally:
                resume.set()
                link.ready.set()

    def test_idle_connection_is_replaced(self):
        server, remote = self.client(self.allow())
        remote.request("/v1/hello")
        stamp, connection = remote.pool.get_nowait()
        original = connection.sock
        remote.pool.put_nowait((stamp-3.5, connection))
        self.assertEqual(remote.request("/v1/hello")[0], 200)
        self.assertEqual(original.fileno(), -1)

    def test_reuse_starts_header_timer_at_first_byte(self):
        handler = wire.Handler.__new__(wire.Handler)
        handler.connection = Mock()
        handler.client_address = ("127.0.0.1", 5000)
        handler.server = Mock()
        handler.server.app.sources = set()
        handler.requestline_seen = True
        handler.rfile = Mock()
        events = []
        handler.rfile.peek.side_effect = lambda _: events.append("byte") or b"P"
        with patch.object(threading, "Timer") as timer, patch.object(wire.http.server.BaseHTTPRequestHandler, "handle_one_request"):
            timer.return_value.start.side_effect = lambda: events.append("timer")
            handler.handle_one_request()
            timer.assert_called_once_with(5, handler.expire)
        self.assertEqual(events, ["byte", "timer"])

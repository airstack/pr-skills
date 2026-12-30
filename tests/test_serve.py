"""Loopback only. No real units, providers or machine homes."""

from contextlib import closing
import http.client
import http.server
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from aos.core import claims, uid
from aos.host.cli import installed_commands
from aos.host.projects import save
from aos.net import SERIES, read, unpack, wire
from aos.net.ledger import Ledger, key
from tests.test_host import repo


class Cut(http.server.BaseHTTPRequestHandler):
    """Forward one request, optionally delaying it or throwing away its answer."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.set()
        if self.server.mode == "cut":
            return
        self.server.release.wait(8)
        with closing(http.client.HTTPConnection(*self.server.target, timeout=8)) as upstream:
            upstream.request("POST", self.path, data, dict(self.headers))
            response = upstream.getresponse()
            self.server.answer = response.status, json.loads(response.read())
            self.server.complete.set()


class Network(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.repo = self.base/"checkout"
        repo(self.repo)
        self.hub = self.base/"hub"
        self.spoke = self.base/"spoke"
        self.server = self.hub/"serve"/SERIES
        self.link = self.spoke/"link"/SERIES
        bin = self.base/"bin"
        bin.mkdir()
        for tool in ("systemctl", "loginctl", "t3", "gh"):
            exe = bin/tool
            exe.write_text("#!/bin/sh\nexit 0\n")
            exe.chmod(0o700)
        self.env = dict(HOME=str(self.base), PATH=f"{bin}:/usr/bin:/bin", PYTHONPATH=str(Path.cwd()),
                        CODEX_THREAD_ID="test", XDG_CONFIG_HOME=str(self.base/"config"))
        self.run_cli(self.hub, "project", "init", "--id", "p7", "--alias", "hub")
        self.token = json.loads(self.run_cli(self.hub, "serve", "add", "north").stdout)["token"]
        self.machine = self.token.split(".")[0]
        save(self.server/"settings.json", dict(port=0))
        self.start_hub()
        self.run_cli(self.spoke, "link", "enable", self.url, "--token", "-", data=self.token.encode())
        self.start_link()

    def run_cli(self, home, *words, code=0, data=None):
        script = """
import sys
from aos.core import claims
claims.BOOT = sys.argv.pop(1)
from aos.host.cli import main
sys.exit(main(sys.argv[1:]))
"""
        boot = "spoke" if home == self.spoke else claims.BOOT
        result = subprocess.run([sys.executable, "-BP", "-c", script, boot, *words], cwd=self.repo,
                                env=self.env | dict(AIRSTACK_AOS_HOME=str(home)), input=data,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, (words, result.stdout, result.stderr))
        return result

    def launch(self, home, script):
        process = subprocess.Popen([sys.executable, "-BP", "-c", script], cwd=self.repo,
                                   env=self.env | dict(AIRSTACK_AOS_HOME=str(home)))
        self.addCleanup(self.stop, process)
        return process

    def stop(self, process):
        process.kill()
        process.wait(timeout=5)

    def until(self, process, condition):
        end = time.monotonic()+8
        while time.monotonic() < end:
            if condition():
                return
            self.assertIsNone(process.poll())
            try:
                process.wait(timeout=.01)
            except subprocess.TimeoutExpired:
                pass
        self.fail("service did not become ready")

    def start_hub(self):
        self.h = self.launch(self.hub, """
from aos.net import directory
from aos.net.hub import run
run(directory('serve'), lambda: '127.0.0.1')
""")
        self.until(self.h, lambda: read(self.server/"address.json"))
        self.url = "http://127.0.0.1:"+str(read(self.server/"address.json")[1])

    def start_link(self):
        self.l = self.launch(self.spoke, """
from aos.core import claims
claims.BOOT = "spoke"
from aos.net.link import Link
from aos.net import directory, wire
from aos.integrations.t3.transport import ThreadNotFound

class Fake:
    def thread_list(self, project, timeout):
        return [{"threadId":"demo"}]

    def thread_status(self, thread, timeout):
        if thread == "missing":
            raise ThreadNotFound()
        return dict(pendingRequestCount=1)

    def thread_send(self, thread, text, timeout):
        if text == "cut":
            raise TimeoutError

root = directory("link")
link = Link(root)
link.runner.transport = Fake()
wire.start(wire.Local(root/"link.sock", link))
link.loop()
""")
        self.until(self.l, lambda: (read(self.link/"contact.json", {}).get("process","").split("/")[2:3]
                                    == [str(self.l.pid)]))

    def test_all_usage_errors_offline(self):
        import os
        from contextlib import chdir, redirect_stdout, redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from aos.host.cli import main
        from aos.host import projects

        self.stop(self.l)
        self.enterContext(chdir(self.repo))
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        os.environ["AIRSTACK_AOS_HOME"] = str(self.hub)
        layers = projects.resolve()
        self.enterContext(patch.object(projects, "resolve", return_value=layers))

        def usage(home, path):
            os.environ["AIRSTACK_AOS_HOME"] = str(home)
            with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                status = main([*path.split(), "--invalid", "--json"])
            self.assertEqual(status, 2)
            return out.getvalue(), err.getvalue()

        commands = installed_commands()
        for path in commands.parsers:
            if commands.places[path] == "hub":
                with self.subTest(path=path):
                    self.assertEqual(usage(self.spoke, path), usage(self.hub, path))

    def test_commands(self):
        for words in (("config", "project.id"), ("seat", "list"), ("inbox", "--help")):
            local = self.run_cli(self.hub, *words)
            remote = self.run_cli(self.spoke, *words)
            self.assertEqual((remote.stdout, remote.stderr), (local.stdout, local.stderr))
        self.run_cli(self.spoke, "seat", "start", "director")
        context, = read(self.link/"contexts.json").values()
        self.assertRegex(context["alias"], "^@director-")
        self.until(self.l, lambda: read(self.link/"hub.json"))
        self.assertEqual(read(self.link/"hub.json"), dict(environment=None, threads=dict(p7={})))
        self.run_cli(self.spoke, "inbox", "send", "board:main", "Hello", "--body-file=-", data=b"private")
        self.run_cli(self.spoke, "report", "board:main")
        self.assertFalse((self.spoke/"projects").exists())
        self.run_cli(self.spoke, "seat", "protocol")
        self.run_cli(self.spoke, "doctor")
        self.run_cli(self.spoke, "events", "export", "--protocol", "aos/0.10", code=2)
        self.stop(self.l)
        self.run_cli(self.spoke, "inbox", "--help")
        self.run_cli(self.spoke, "seat", "list", "--bad", code=2)
        self.run_cli(self.spoke, "inbox", "send", "issue:1", "hi", code=7)


    def client(self):
        remote = wire.Remote(self.url, self.token)
        self.addCleanup(remote.close)
        remote.generation = read(self.link/"contact.json")["generation"]
        return remote

    def request(self, path="seat start", words=None):
        from tests.test_serve_state import call
        now = time.time()
        item = call(path, created=now, deadline=now+30)
        item.update(instance=dict(process="spoke/pid:[1]/9/1"), words=words or ["seat", "start", "director"],
                    role=dict(name="director", text="local protocol", reading="", steering=None))
        return item

    def test_proxy(self):
        from aos.net.link import query
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        remote = self.client()
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cut) as proxy:
            proxy.target = wire.endpoint(self.url)
            wire.start(proxy)
            try:
                with ThreadPoolExecutor(2) as pool:
                    for mode in ("cut", "delay", "drop"):
                        proxy.mode = mode
                        proxy.received, proxy.release, proxy.complete = Event(), Event(), Event()
                        item = self.request()
                        client = wire.Remote("http://127.0.0.1:"+str(proxy.server_port), self.token)
                        client.generation = remote.generation
                        pending = pool.submit(client.request, "/v1/calls", item)
                        self.assertTrue(proxy.received.wait(5))
                        if mode == "delay":
                            self.assertEqual(query(remote, item, "resolve")[1]["state"], "refused")
                        proxy.release.set()
                        with self.assertRaises(http.client.RemoteDisconnected):
                            pending.result(10)
                        result = query(remote, item, "resolve")[1]
                        if mode == "drop":
                            self.assertEqual(result["state"], "done")
                            self.assertEqual(remote.request("/v1/calls", item)[1], result)
                            # No acknowledgement. The next page must be the first answer.
                            page = self.request("inbox", ["inbox"])
                            answer = remote.request("/v1/calls", page)[1]
                            self.assertIn(b"Recovered page from", unpack(answer["out"]))
                            self.assertIn(b"local protocol", unpack(answer["out"]))
                        else:
                            self.assertEqual(result["state"], "refused")
                            self.assertEqual(remote.request("/v1/calls", item)[1]["state"], "refused")
            finally:
                proxy.shutdown()

    def test_generation_limits_and_signature(self):
        from unittest.mock import patch
        remote = self.client()
        wrong = wire.Remote(self.url, self.machine+"."+"00"*32)
        with self.assertRaises(ConnectionError):
            wrong.request("/v1/hello")
        with patch.object(wire, "uid", return_value=uid()):
            _, first = remote.request("/v1/hello")
            with self.assertRaises(ConnectionError):
                remote.request("/v1/hello")
        _, second = remote.request("/v1/hello")
        self.assertEqual(remote.request("/v1/hello", dict(challenge=first["challenge"], boot="other"))[0], 400)
        self.assertEqual(remote.request("/v1/calls", self.request() | dict(project="elsewhere"))[0], 400)
        self.assertEqual(remote.request("/v1/hello", dict(challenge=second["challenge"], boot="other"))[0], 200)
        self.assertEqual(remote.request("/v1/link", dict(seq=100, gone=[], results=[]))[0], 409)
        with closing(http.client.HTTPConnection(*wire.endpoint(self.url))) as conn:
            conn.request("POST", "/v1/calls", headers={"Content-Length": str((2 << 20)+1)})
            self.assertEqual(conn.getresponse().status, 413)
        for path in (self.server/"serve.sock", self.link/"link.sock", self.link/"token",
                     self.server/self.machine, self.server/"machines"/(self.machine+".json")):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_link_killed_after_wait(self):
        from aos.net.spoke import Unix
        from aos.net import encode

        def send(path, words):
            item = self.request(path, words)
            item["instance"] = dict(process=claims.identity().replace(claims.BOOT, "spoke"))
            with closing(Unix(self.link/"link.sock", 12)) as conn:
                conn.request("POST", "/call", encode(item))
                result = json.loads(conn.getresponse().read())
            self.assertEqual(result.get("exit"), 0, result)
            return result

        start = send("seat start", ["seat", "start", "director"])
        from aos.net.link import query
        query(self.client(), start, "ack")
        words = ["inbox", "--wait", "--timeout", "0"]
        page = send("inbox --wait", words)
        self.stop(self.l)
        self.start_link()
        recovered = send("inbox --wait", words)
        self.assertIn(b"Recovered page from", unpack(recovered["out"]))
        self.assertIn(unpack(page["out"]).strip(), unpack(recovered["out"]))

    def test_hub_and_spoke(self):
        import sqlite3
        from aos.integrations.t3.transport.remote import RemoteTransport

        self.env["T3CODE_THREAD_ID"] = "demo"
        self.run_cli(self.spoke, "seat", "start", "director")
        waiter = self.launch(self.spoke, """
from pathlib import Path
from aos.core import claims
claims.BOOT = "spoke"
from aos.host.cli import main
from contextlib import redirect_stdout
with Path("page").open("w") as output, redirect_stdout(output):
    status = main(["inbox", "--wait", "--timeout", "15", "--batch-window", "0"])
raise SystemExit(status)
""")
        del self.env["T3CODE_THREAD_ID"]
        with closing(sqlite3.connect(self.hub/"projects/p7/state/state.sqlite")) as db:
            self.until(waiter, lambda: db.execute("SELECT 1 FROM waits").fetchone())
            alias, provider, instance, hint = db.execute(
                "SELECT alias,provider,instance,hint FROM presence WHERE thread='demo'").fetchone()
            self.assertIn("demo", hint)
            self.assertEqual(provider, "t3@north")
            self.assertEqual(json.loads(instance)[0], self.machine)
        self.run_cli(self.hub, "inbox", "send", alias, "Mail from hub")
        self.assertEqual(waiter.wait(timeout=12), 0)
        self.assertIn("Mail from hub", (self.repo/"page").read_text())
        transport = RemoteTransport(self.hub, "north", "p7")
        self.assertEqual(transport.thread_status("demo", 4), dict(pendingRequestCount=1))

    def test_unix_jobs(self):
        from aos.net.spoke import Unix
        from aos.net import encode

        def job(op, args, ident=None):
            data = dict(machine=self.machine, op=op, args=args, execution=7, id=ident or uid(), timeout=4)
            with closing(Unix(self.server/"serve.sock", 6)) as socket:
                socket.request("POST", "/v1/jobs", encode(data))
                response = socket.getresponse()
                return response.status, json.loads(response.read())

        self.assertEqual(job("thread_list", ["project"]), (200, dict(result=[dict(threadId="demo")])))
        self.assertEqual(job("thread_status", ["demo"]), (200, dict(result=dict(pendingRequestCount=1))))
        self.assertEqual(job("thread_status", ["missing"])[0], 404)
        send = uid()
        self.assertEqual(job("thread_send", ["demo", "first"], send)[0], 200)
        self.assertEqual(job("thread_send", ["demo", "second"], send)[0], 409)
        self.assertEqual(job("thread_send", ["demo", "cut"])[0], 409)
        path = self.server/"machines"/(self.machine+".json")
        record = read(path)
        record["contact"]["mono"] -= 31
        save(path, record)
        self.assertEqual(job("thread_list", ["project"])[0], 503)

    def test_queue_restart(self):
        self.run_cli(self.spoke, "seat", "start", "director")
        self.stop(self.l)
        words = ("inbox", "send", "board:main", "Queued")
        first = self.run_cli(self.spoke, *words)
        self.assertIn(b"Not delivered", first.stdout)
        self.assertEqual(self.run_cli(self.spoke, *words).stdout, first.stdout)
        self.run_cli(self.spoke, "inbox", "send", "@owner-99", "Direct")
        board, direct = [read(path) for path in sorted((self.link/"pending").glob("*.json"))]
        self.assertNotIn("direct", board)
        self.assertEqual(direct["direct"], dict(to="@owner-99", title="Direct"))
        self.run_cli(self.spoke, "link", "disable", code=3)
        self.start_link()
        self.until(self.l, lambda: not any((self.link/"pending").glob("*.json")))
        results = read(self.link/"results.json")
        self.assertEqual(next(iter(results.values()))["exit"], 0)

    def test_concurrent_repeat_and_restart(self):
        from concurrent.futures import ThreadPoolExecutor

        remote = self.client()
        item = self.request()
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: remote.request("/v1/calls", item), range(2)))
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(replies[0][1]["exit"], 0)
        ledger = Ledger(self.server)
        self.assertEqual(ledger.status(key(self.machine, item["id"]))["state"], "done")
        self.stop(self.h)
        self.stop(self.l)
        (self.server/"address.json").unlink()
        self.start_hub()
        again = wire.Remote(self.url, self.token)
        self.addCleanup(again.close)
        again.generation = remote.generation
        self.assertEqual(again.request("/v1/calls", item), replies[0])


class Registration(unittest.TestCase):
    def test_all_commands(self):
        commands = installed_commands()
        for path in commands.commands:
            with self.subTest(path=path):
                self.assertIn(commands.places[path], ("hub", "refuse"))
                self.assertIsInstance(commands.files[path], tuple)

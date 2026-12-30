"""Threads on another machine, with a stand-in for the local server on its Unix socket."""

from dataclasses import replace
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socketserver
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.core import machines
from aos.host import reach
from aos.integrations.t3.transport import T3Error, ThreadNotFound
from aos.integrations.t3.transport.remote import RemoteTransport
from aos.sdk import SendUncertain, WakeUncertain
from tests.test_coordination import CoordinationCase

SPOKE = "d" * 32


class Server:
    """Records each job. `answer` returns a status and a body, or None to cut the connection."""

    def __init__(self, case, folder):
        self.jobs, self.answer = [], lambda job: (200, {"result": None})
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def address_string(self):
                return "local"

            def log_message(self, *args):
                pass

            def do_POST(self):
                job = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.jobs.append(job | {"path": self.path})
                self.close_connection = True
                if reply := outer.answer(job):
                    body = json.dumps(reply[1]).encode()
                    self.send_response(reply[0])
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        class Listener(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        self.server = Listener(str(folder / "serve.sock"), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        case.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def thread(**fields):
    return dict(threadId="far", projectId="p", status="completed", settled=True, archived=False,
                pendingRequestCount=0, latestRunId="old") | fields


class Transport(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.home), T3CODE_THREAD_ID=""))
        self.folder = machines.directory(self.home)
        machines.write(self.folder, SPOKE, name="devops3", projects=["p7"], contact=machines.contact())
        self.server = Server(self, self.folder)
        self.remote = RemoteTransport(self.home, "devops3", "p7")
        self.harness = Harness(None, "local", "harness", settings=dict(project=dict(id="p7"))).for_provider("t3@devops3")

    def error(self, kind, text, call, *args):
        with self.assertRaises(kind) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), text)

    def test_jobs(self):
        self.server.answer = lambda job: (200, {"result": [thread()] if job["op"] == "thread_list" else thread()})
        self.assertEqual(self.harness.observe("far")["availability"], "dormant")
        self.assertEqual(self.harness.summaries("p", 5)["far"]["availability"], "dormant")
        self.remote.execution = 7
        self.remote.thread_send("far", "text", 3)
        read, listed, sent = self.server.jobs
        self.assertEqual([(j["path"], j["machine"], j["op"], j["args"], j["execution"]) for j in self.server.jobs], [
            ("/v1/jobs", SPOKE, "thread_status", {"thread": "far"}, None),
            ("/v1/jobs", SPOKE, "thread_list", {"project": "p"}, None),
            ("/v1/jobs", SPOKE, "thread_send", {"thread": "far", "text": "text"}, 7),
        ])
        self.assertEqual(sent["timeout"], 3)
        self.assertEqual(len({job["id"] for job in self.server.jobs}), 3)

    def test_answers_of_a_read(self):
        self.server.answer = lambda job: (404, {"error": "thread_not_found"})
        self.assertEqual(self.harness.observe("far")["availability"], "missing")
        # A link that is down says nothing about the thread.
        for reply, text in (
            ((503, {"error": "unreachable"}), "machine unreachable"),
            ((404, {"error": "other"}), "other"),
            ((502, {"error": "T3 show timed out"}), "T3 show timed out"),
            ((502, {"error": "two\nlines"}), "T3 failed on the other machine"),
            ((200, {}), "T3 failed on the other machine"),
            (None, "T3 failed on the other machine"),
        ):
            with self.subTest(reply=reply):
                self.server.answer = lambda job: reply
                self.error(T3Error, text, self.harness.observe, "far")
        self.server.answer = lambda job: time.sleep(1)
        self.error(T3Error, "T3 status timed out", self.harness.observe, "far", 0.1)

    def test_only_a_refusal_proves_that_nothing_was_sent(self):
        send = lambda: self.remote.thread_send("far", "text", 0.3)
        for reply in ((409, {"error": "uncertain"}), (500, {}), (200, {}), None):
            with self.subTest(reply=reply):
                self.server.answer = lambda job: reply
                self.assertRaises(SendUncertain, send)
        self.server.answer = lambda job: time.sleep(1)
        self.assertRaises(SendUncertain, send)
        for status, error, kind in ((503, "unreachable", T3Error), (502, "refused", T3Error),
                                    (404, "thread_not_found", ThreadNotFound)):
            self.server.answer = lambda job: (status, {"error": error})
            self.assertRaises(kind, send)
        self.assertEqual(len(self.server.jobs), 8)

    def test_no_server_and_no_machine(self):
        other = RemoteTransport(self.home, "devops4", "p7")
        self.assertFalse(other.available(wake=True))
        self.error(T3Error, "machine unreachable", other.thread_send, "far", "text", 1)
        local = Harness(None, "local", "harness", settings=dict(project=dict(id="p7")))
        self.assertIsNone(local.for_provider("t3@devops4"))
        self.assertIsNone(local.for_provider("other@devops3"))
        # A project that was removed from the machine has no transport there.
        machines.write(self.folder, SPOKE, projects=["another"])
        self.assertIsNone(Harness(None, "local", "harness", settings=dict(project=dict(id="p7")))
                          .for_provider("t3@devops3"))
        self.error(T3Error, "machine unreachable", self.remote.thread_send, "far", "text", 1)
        self.assertEqual(self.server.jobs, [])
        machines.write(self.folder, SPOKE, projects=["p7"])
        (self.folder / "serve.sock").unlink()
        self.error(T3Error, "aos serve is down", self.remote.thread_send, "far", "text", 1)

    def test_open_question_and_uncertain_send(self):
        wake = lambda: self.harness.wake("far", "@owner-1", 1, time.monotonic() + 5, 0.2, lambda **_: True)
        self.server.answer = lambda job: (200, {"result": thread(pendingRequestCount=1)})
        self.assertIsNone(wake()[1])
        self.assertEqual([job["op"] for job in self.server.jobs], ["thread_status"])
        self.server.answer = lambda job: None if job["op"] == "thread_send" else (200, {"result": thread()})
        self.assertRaises(WakeUncertain, wake)
        self.assertEqual([job["op"] for job in self.server.jobs].count("thread_send"), 1)


class RemoteWake(CoordinationCase):
    """The same rules as for a thread of the hub: mail, one read, one send, one hold."""

    def test_wake_and_refresh_through_the_server(self):
        folder = machines.directory(self.host.store.root.parents[1])
        # The hub's own T3 must not take part.
        self.enterContext(patch.dict(os.environ, T3CODE_THREAD_ID="", PATH=""))
        machines.write_server(folder)
        machines.write(folder, SPOKE, name="devops3", projects=["p7"], contact=machines.contact())
        server = Server(self, folder)
        sent = lambda: any(job["op"] == "thread_send" for job in server.jobs)

        def answer(job):
            state = thread(status="running", settled=False, latestRunId="new") if sent() else thread()
            return 200, {"result": [state] if job["op"] == "thread_list" else state}

        server.answer = answer
        self.people["b"] = replace(self.people["b"], machine=SPOKE, process="5b0e5b0e-0000-4000-8000-000000000001/pid:[1]/7/7", thread="far",
                                   thread_provider="t3@devops3", remote=True)
        self.db.execute("UPDATE maintenance SET swept=?,backed=?", (time.time(), time.time()))
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        target = self.alias("b")
        execution = self.token("b").execution

        def sample():
            self.db.execute("UPDATE seats SET last_seen=1 WHERE id IN (SELECT seat FROM threads)")
            self.db.execute("UPDATE thread_polls SET due=0")
            reach.refresh(self.host.store, self.layers.providers["fake"], 120)

        sample()
        self.assertEqual(self.row("SELECT availability,project FROM threads")[:], ("dormant", "p"))
        self.assertIn(f"woke {target}", self.run_as("a", "inbox", "ask", target, "check"))
        [send] = [job for job in server.jobs if job["op"] == "thread_send"]
        self.assertEqual((send["execution"], send["machine"]), (execution, SPOKE))
        server.answer = lambda job: (503, {"error": "unreachable"})
        sample()
        row = self.row("SELECT availability,restriction FROM threads")
        self.assertEqual(row[:], (None, "refresh failed (machine unreachable)"))


if __name__ == "__main__":
    unittest.main()

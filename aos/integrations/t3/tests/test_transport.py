"""Offline acceptance cases numbered as in the approved T3 MCP transport spec."""
from contextlib import redirect_stdout, redirect_stderr, suppress
from io import StringIO
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.integrations.t3 import auth, health, settings
from aos.sdk import SendUncertain
from aos.integrations.t3.transport import mcp, ThreadNotFound, T3Error
from aos.integrations.t3.transport.auto import AutoTransport
from aos.integrations.t3.transport.t3_cli import T3CLI
from aos.host import cli
from aos.integrations.t3.commands import command
from tests import thread_state
from . import server, errors


class ThreadEvidence(unittest.TestCase):
    def test_transport_only_supplies_thread_status_and_send(self):
        class Transport:
            def thread_send(self, thread, text, timeout):
                self.sent = thread, text

            def thread_status(self, thread, timeout):
                return dict(status="completed", settled=not hasattr(self, "sent"), archived=False,
                            latestRunId="new" if hasattr(self, "sent") else "old", pendingRequestCount=0, ignored="private")

        transport = Transport()
        adapter = Harness(None, "t3", "harness", transport=transport)
        state, receipt = adapter.wake("abc", "@owner-7", 2, time.monotonic()+5, 1)
        self.assertEqual(transport.sent[0], "abc")
        self.assertIn("@owner-7 has 2 pending", transport.sent[1])
        self.assertNotIn("ignored", state)
        self.assertEqual(receipt, "woke @owner-7 (T3 thread abc)")

    def test_missing_run_id_is_not_evidence_of_a_change(self):
        from aos.sdk import WakeUncertain

        class Transport:
            sent = False

            def thread_send(self, thread, text, timeout):
                self.sent = True

            def thread_status(self, thread, timeout):
                state = dict(status="completed", settled=True, archived=False, pendingRequestCount=0)
                if self.sent:
                    state["latestRunId"] = "possibly-old"
                return state

        transport = Transport()
        harness = Harness(None, "t3", "harness", transport=transport)
        with self.assertRaises(WakeUncertain):
            harness.wake("abc", "owner", 1, time.monotonic()+5, 1)
        self.assertTrue(transport.sent)


class Transport(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home / "t3"
        directory = self.home / "bin"
        directory.mkdir()
        self.log = self.home / "calls"
        thread_state.stub(directory)
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.home), PATH=str(directory),
                                     TEST_MODE="settled", TEST_CALLS=str(self.log)))
        self.server = server.Server(self)
        self.auto = AutoTransport(self.root, "auto")
        self.addCleanup(lambda: self.auto.client and self.auto.client.close())

    def run_command(self, *words):
        return command(["mcp", *words], self.home, None, dry_run=False)

    def enable(self, *args):
        self.run_command("enable", "--url", self.server.url, *args)
        self.client = self.auto.select()
        self.assertIsNotNone(self.client)

    def change(self, **kw):
        data = auth.load_secret(self.root)
        data["current"].update(kw)
        settings.save(self.root / auth.CURRENT, data)

    def maintain(self):
        self.auto.maintain(time.monotonic()+5)

    def test_shared_machine_settings(self):
        settings.private(self.root, True)
        path = self.root / "config.jsonc"
        settings.save(path, {"future": 1, "mcp": {"future": 2}})
        cfg = settings.machine(self.root)
        self.assertNotIn("future", cfg)
        settings.save_machine(self.root, cfg)
        saved = json.loads(path.read_text())
        self.assertEqual(saved["future"], 1)
        self.assertEqual(saved["mcp"]["future"], 2)

    def test_01_mapping(self):
        self.enable()
        s = self.server
        s.pages = {None: dict(threads=[1], nextCursor="a"), "a": dict(threads=[2], nextCursor="a")}
        for s.text, s.sse in ((True, False), (False, True)):
            self.assertEqual(self.client.thread_list("project", 2), [1, 2])
        s.errors["t3_thread_read"] = [404]
        self.assertIn("blockedOnThreadWait", self.client.thread_status("target", 2))
        self.assertEqual(s.requests.count("initialize"), 3)
        s.answer = {"thread": {"status": "idle"}}
        self.assertEqual(self.client.thread_status("target", 2), {"status": "idle"})
        for error in (dict(code="thread_not_found"), dict(message=errors.MISSING+errors.HINT)):
            s.answer = dict(error=error)
            with self.assertRaises(ThreadNotFound):
                self.client.thread_status("target", 1)
        s.answer = dict(error=dict(message="private"))
        with self.assertRaises(mcp.ToolError):
            self.client.thread_status("target", 1)
        del s.answer
        s.delay = .15
        self.assertEqual(self.client.thread_list("project", .24), [1])

    def test_numeric_page_offsets(self):
        self.enable()
        self.server.pages = {None: dict(threads=[1], nextCursor=21), 21: dict(threads=[2], nextCursor=21)}
        self.assertEqual(self.client.thread_list("project", 2), [1, 2])

    def test_live_pre_dispatch_failures(self):
        for payload, send, error, message in (
            (errors.READ_ONLY_SEND, True, mcp.ToolError, "T3 MCP access denied"),
            (errors.MISSING_READ, False, ThreadNotFound, "thread not found"),
        ):
            result = dict(isError=True, content=[dict(type="text", text=json.dumps(payload))])
            with self.assertRaisesRegex(error, message):
                mcp.T3MCP._result(dict(result=result), "target", send)

        self.enable()
        status, message = errors.NOT_PAIRED
        self.server.errors["t3_thread_read"] = [status]
        with self.assertRaisesRegex(mcp.HTTPError, message):
            self.client.thread_status("target", 2)
        # Reserve a local port without listening. No request can be dispatched.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
            with self.assertRaisesRegex(T3Error, errors.SERVER_DOWN):
                mcp.exchange(url, time.monotonic()+2, data={}, send=True)

    def test_02_environment_and_home(self):
        self.enable()
        original = next(self.root.glob("cli-env-*"))
        with patch.dict(os.environ, T3CODE_HOME=str(self.home)):
            self.assertIsNone(self.auto.select())
            health.environment(self.root, time.monotonic()+2)
            os.environ["T3CODE_HOME"] += "/../"+self.home.name
            self.assertIsNotNone(self.auto.select())
        with patch.dict(os.environ, PATH=""):
            self.assertIsNone(self.auto.select())
            with self.assertRaisesRegex(T3Error, "T3 unavailable"):
                self.auto.thread_status("target", 4)
        data = json.loads(original.read_text())
        settings.save(original, dict(data, at=0))
        self.assertFalse(self.auto.health())
        self.assertIsNone(self.auto.select())
        with patch.object(auth, "cli", side_effect=T3Error()):
            health.environment(self.root, time.monotonic()+2)
        self.assertFalse(original.exists())
        settings.save(original, dict(data, environment_id="different"))
        self.assertIsNone(self.auto.select())
        self.assertIn("different T3 environment", self.auto.health()[0])

    def test_03_confirmation(self):
        self.enable()
        os.environ["TEST_MODE"] = "deleted"
        harness = Harness(None, "t3", "harness", transport=self.auto)
        self.assertEqual(harness.observe("target")["availability"], "missing")
        self.server.env = "changed"
        with self.assertRaisesRegex(T3Error, "unavailable"):
            harness.observe("target")
        self.assertTrue(health.read(self.root)["breaker"]["open"])

    def test_04_read_budget_and_breaker(self):
        self.enable()
        for status in (401, 403, 500):
            self.server.errors["initialize"] = [status]
            with patch.object(self.auto.cli, "thread_status", return_value={}) as fallback:
                self.auto.thread_status("target", 4)
                self.assertGreaterEqual(fallback.call_args.args[-1], 2.5)
            health.update(self.root, time.monotonic()+1)
        self.server.delay = 1
        # On a busy host the slow read can use up the time for the CLI. Both results open the breaker.
        with suppress(T3Error):
            self.auto.thread_status("target", 3.2)
        self.assertIsNone(self.auto.select())
        n = len(self.server.requests)
        self.auto.thread_status("target", 4)
        self.assertEqual(len(self.server.requests), n)
        health.update(self.root, time.monotonic()+1)
        with patch.object(socket, "create_connection", side_effect=ConnectionRefusedError):
            self.assertIn("threadId", self.auto.thread_status("target", 4))

    def test_05_pin(self):
        self.enable()
        harness = Harness(None, "t3", "harness", transport=self.auto)
        self.server.errors["t3_thread_read"] = [500]
        harness.wake("target", "owner", 1, time.monotonic()+6, 1)
        self.assertNotIn("t3_thread_send", self.server.requests)
        self.assertEqual(thread_state.count("target"), 1)
        health.update(self.root, time.monotonic()+1)
        self.server.errors["t3_thread_send"] = [403]
        with self.assertRaisesRegex(T3Error, "access denied"):
            harness.wake("other", "owner", 1, time.monotonic()+6, 1)
        self.assertEqual(thread_state.count("other"), 0)
        self.assertIn("access too low", self.auto.health()[0])

    def test_slow_reservation_does_not_shorten_the_fixed_route(self):
        # The command line transport, and then the direct one.
        for direct in (False, True):
            with self.subTest(direct=direct):
                if direct:
                    self.enable()
                harness = Harness(None, "t3", "harness", transport=self.auto)
                clock, late, limits = time.monotonic, [0], []
                route = type(self.auto.for_wake(time.monotonic()+10))
                send, read = route.thread_send, route.read

                def gate(**_):
                    late[0] += 6  # Four of ten seconds are left.
                    return True

                def sending(self, thread, text, timeout):
                    limits.append(min(self.deadline - time.monotonic(), timeout))
                    return send(self, thread, text, timeout)

                def reading(self, method, arg, deadline):
                    limits.append(deadline - time.monotonic())
                    return read(self, method, arg, deadline)
                with patch("time.monotonic", lambda: clock() + late[0]), patch.object(route, "thread_send", sending), \
                        patch.object(route, "read", reading):
                    harness.wake(f"slow{direct}", "owner", 1, time.monotonic()+10, 5, gate)
                sent, check = limits[1:3]
                self.assertGreater(sent, 4.9)
                self.assertGreater(check, 4)

    def test_06_outcomes(self):
        self.enable()
        s = self.server
        for message in errors.REFUSED:
            s.answer = dict(error=dict(message=message))
            with self.assertRaises(T3Error) as ctx:
                self.client.thread_send("target", "work", 1)
            self.assertNotIsInstance(ctx.exception, SendUncertain)
        for error in (dict(message=errors.PROJECT), dict(message=errors.RECHECK), dict(code="capability_denied")):
            s.answer = dict(error=error)
            with self.assertRaises(SendUncertain):
                self.client.thread_send("target", "work", 1)
        del s.answer
        for status in (401, 403, 404, 500):
            s.errors["t3_thread_send"] = [status]
            with self.assertRaises(mcp.HTTPError if status < 404 else SendUncertain):
                self.client.thread_send("target", "work", 1)
        self.assertEqual(thread_state.count("target"), 0)
        for i, s.fault in enumerate(("after", "truncated"), 1):
            with self.assertRaises(SendUncertain):
                self.client.thread_send("target", "work", 1)
            self.assertEqual(thread_state.count("target"), i)
        for error in (subprocess.TimeoutExpired("stub", 1), subprocess.CalledProcessError(7, "stub")):
            with patch.object(subprocess, "run", side_effect=error), self.assertRaises(SendUncertain):
                T3CLI().thread_send("target", "work", 1)

    def test_linked_environment(self):
        self.enable()
        s = self.server
        # The answer of T3 v0.1.18: packages/contracts/src/orchestratorMcp.ts:738
        receipt = dict(threadId="target", link="[x](t3-thread://v2/env/target)", messageId="m", runId="r", taskId="n",
                       status="queued", delivery="queued", read=False, next="later field")
        s.answer = receipt | dict(thread=dict(status="idle"))
        with patch.object(mcp.T3MCP, "_post", autospec=True, side_effect=mcp.T3MCP._post) as post:
            self.client.thread_status("target", 1, "env-2")
            self.client.thread_send("target", "work", 1, environment="env-2")
            self.client.thread_status("target", 1)
        sent = [c.args[2]["arguments"].get("environmentId") for c in post.call_args_list if c.args[1] == "tools/call"]
        self.assertEqual(sent, ["env-2", "env-2", None])

        for delivery in ("started", "steered", "restarted"):
            s.answer = receipt | dict(delivery=delivery)
            self.client.thread_send("target", "work", 1)
        for bad in (dict(unexpected=True), receipt | dict(threadId="other"), receipt | dict(delivery="maybe"),
                    receipt | dict(messageId=""), {k: v for k, v in receipt.items() if k != "runId"}):
            s.answer = bad
            with self.subTest(bad=bad), self.assertRaises(SendUncertain):
                self.client.thread_send("target", "work", 1)

        def failed(message, environment, read=False):
            s.answer = dict(error=dict(message=message, code="orchestration_error"))
            with self.assertRaises((T3Error, SendUncertain)) as caught:
                if read:
                    self.client.thread_status("target", 1, environment)
                else:
                    self.client.thread_send("target", "work", 1, environment=environment)
            return caught.exception

        for messages, reason in ((errors.NO_LINK, "no working T3 link"), (errors.NOT_RUN, "did not answer"),
                                 ((errors.LINK_ACCESS,), "access denied")):
            for message in messages:
                with self.subTest(message=message):
                    for read in (False, True):
                        error = failed(message, "env-2", read)
                        self.assertNotIsInstance(error, SendUncertain)
                        self.assertIn(reason, str(error))
                    # The same words for a thread of this machine prove nothing.
                    self.assertIsInstance(failed(message, None), SendUncertain)
        for message in errors.MAY_HAVE_RUN:
            self.assertIsInstance(failed(message, "env-2"), SendUncertain)
        self.assertIsInstance(failed(errors.MISS, "env-2"), ThreadNotFound)

    def test_07_dispatch_gate_and_cap(self):
        self.enable()
        self.client.thread_status("target", 1)
        self.client.close()
        release = threading.Event()
        resolver = socket.getaddrinfo

        def slow(*args):
            release.wait(2)
            return resolver(*args)

        try:
            with patch.object(socket, "getaddrinfo", slow):
                for _ in range(4):
                    with self.assertRaisesRegex(T3Error, "timed out"):
                        self.client.thread_send("target", "work", .05)
                with self.assertRaisesRegex(T3Error, "busy"):
                    self.client.thread_send("target", "work", .5)
        finally:
            release.set()
        time.sleep(.1)
        self.assertFalse(thread_state.count("target"))
        self.server.delay = .3
        with self.assertRaises(SendUncertain):
            self.client.thread_send("target", "work", .15)
        self.assertEqual(thread_state.count("target"), 1)

    def test_10_deadlines(self):
        self.enable()
        for self.server.fault, self.server.delay in (("trickle", 0), (None, .5)):
            start = time.monotonic()
            with self.assertRaises(T3Error):
                self.client.thread_status("target", .1)
            self.assertLess(time.monotonic()-start, .3)
        with self.client.lock, self.assertRaisesRegex(T3Error, "timed out"):
            self.client.thread_status("target", .05)
        with patch.object(subprocess, "run") as launch, self.assertRaises(TimeoutError):
            T3CLI().thread_send("target", "work", 1, 0)
        launch.assert_not_called()

    def test_11_rotation_and_rejection(self):
        self.enable()
        route = self.auto.for_wake(time.monotonic()+10)
        self.run_command("pair")
        self.assertIn("threadId", route.thread_status("target", 4))
        self.assertIsNot(route.client, self.client)
        self.server.errors["t3_thread_read"] = [401]
        self.auto.thread_status("target", 4)
        self.assertEqual(health.read(self.root)["breaker"]["reason"], "sign-in rejected")
        self.assertEqual(auth.load_metadata(self.root)["state"]["credential"], "ok")
        self.maintain()
        self.assertIsNotNone(self.auto.select())
        self.server.revoked.add(self.server.tokens[-1])
        self.auto.thread_status("target", 4)
        self.maintain()
        self.assertEqual(auth.load_metadata(self.root)["state"]["credential"], "rejected")
        self.assertIsNone(self.auto.select())

    def test_12_auto_and_recovery(self):
        self.enable()
        s = self.server
        s.override = "read-only"
        with self.assertRaises(T3Error):
            self.run_command("pair")
        self.assertTrue(s.tokens[-1] in s.revoked)
        self.assertEqual(self.log.with_suffix(".auth").read_text().splitlines(), ["issue","revoke"]*2)
        s.fail_revoke = True
        save = settings.save

        def fail(path, value):
            if path.name == auth.CURRENT:
                raise OSError
            save(path, value)

        with patch.object(settings, "save", fail):
            for _ in range(2):
                with self.assertRaisesRegex(T3Error, "not cleaned up"):
                    self.run_command("pair")
            self.assertTrue((self.root / auth.NEXT).exists())
            self.assertEqual(len(s.tokens), 3)
        s.fail_revoke = False
        self.maintain()
        self.assertFalse((self.root / auth.NEXT).exists())
        settings.save(self.root / auth.NEXT, auth.load_secret(self.root)["current"])
        self.maintain()
        self.assertFalse(s.tokens[0] in s.revoked)

    def test_13_refusals(self):
        with self.assertRaisesRegex(T3Error, "manual"):
            self.run_command("enable", "--url", "https://example.org/mcp")
        with patch.object(health, "environment", return_value="other"), self.assertRaisesRegex(T3Error, "manual"):
            self.enable()
        for access in settings.ACCESS:
            self.server.override = "read-only" if access != "read-only" else "full-access"
            with self.assertRaisesRegex(T3Error, "grant mismatch"):
                self.enable("--access", access)
        self.assertEqual(len(self.server.revoked), 5)

    def test_14_manual(self):
        with self.assertRaises(T3Error):
            settings.normalize("http://example.org/mcp")
        self.assertEqual(settings.normalize("https://EXAMPLE.org:443/mcp/"), "https://example.org/mcp")
        with patch.dict(os.environ, PATH=""), patch("sys.stdin", StringIO("pair-private\n")):
            self.enable("--pairing", "manual", "--code", "-")
            os.environ["TEST_MODE"] = "deleted"
            with self.assertRaisesRegex(T3Error, "unavailable"):
                self.auto.thread_status("target", 1)
            self.change(expires_at=time.time()+7200)
            self.assertIn("expires", self.auto.health()[0])

    def test_15_renewal(self):
        self.enable()
        self.maintain()
        self.assertEqual(len(self.server.tokens), 1)
        self.change(expires_at=time.time()-35*86400)
        with settings.lock(self.root, "pair.lock", 0):
            self.maintain()
        self.assertEqual(len(self.server.tokens), 1)
        self.maintain()
        self.assertEqual(len(self.server.tokens), 2)
        self.change(expires_at=time.time()+120)
        self.server.revoked.add(self.server.tokens[-1])
        self.maintain()
        self.assertEqual(len(self.server.tokens), 3)
        self.change(expires_at=time.time()+4000)
        self.server.errors["t3_environment_read"] = [500]
        self.maintain()
        self.maintain()
        state = auth.load_metadata(self.root)["state"]["renewal"]
        self.assertEqual(state["failures"], 1)
        self.assertTrue(state["last_attempt"])

    def test_16_lifecycle(self):
        self.enable()
        s = self.server
        old = settings.machine(self.root)
        s.override = "read-only"
        with self.assertRaises(T3Error):
            self.enable("--access", "auto")
        self.assertEqual(settings.machine(self.root), old)
        s.override = None
        s.fail_revoke = True
        for _ in range(2):
            self.run_command("pair")
        self.maintain()
        self.assertEqual(auth.load_metadata(self.root)["retired"], 2)
        settings.save(self.root/"config.jsonc", dict(mcp=dict(old, access="auto")))
        self.assertIsNone(self.auto.select())
        self.assertIn("does not match", self.auto.health()[0])
        s.fail_revoke = False
        self.run_command("disable")
        self.assertEqual(len(s.revoked), 4)
        self.assertFalse((self.root/auth.CURRENT).exists())

    def test_17_project_off(self):
        self.enable()
        self.auto.project = "off"
        n = len(self.server.requests)
        self.maintain()
        self.auto.thread_status("target", 4)
        self.assertEqual(len(self.server.requests), n)
        self.assertFalse(self.auto.health())

    def test_18_early(self):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()), patch.object(cli, "Host", side_effect=AssertionError), \
                patch.object(cli.projects, "resolve", side_effect=ValueError):
            self.assertEqual(cli.main(["t3","mcp","enable","--dry-run","--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["code"], "OK")
        self.assertFalse(self.root.exists())
        self.assertFalse(self.server.requests)

    def test_19_health_contention(self):
        self.enable()
        with settings.lock(self.root, "health.lock", 0):
            health.update(self.root, time.monotonic()+.05, "unreachable")
        self.assertFalse(self.auto.health())
        health.update(self.root, time.monotonic()+1, "unreachable")
        self.assertIn("using CLI", self.auto.health()[0])
        health.update(self.root, time.monotonic()+1)
        self.assertFalse(self.auto.health())

    def test_20_private_files_and_redirects(self):
        with patch.dict(os.environ, HTTP_PROXY="http://127.0.0.1:1", NO_PROXY=""):
            self.enable()
        self.server.errors["initialize"] = [302]
        with self.assertRaises(T3Error) as error:
            self.client.thread_status("target", 2)
        result = command(["status"], self.home, None, dry_run=False)
        for secret in [*self.server.tokens, "pair-private", "session-private"]:
            self.assertFalse(secret in str(error.exception)+str(result))
        path = self.root/auth.CURRENT
        path.chmod(0o644)
        self.assertIsNone(self.auto.select())
        path.chmod(0o600)
        self.root.chmod(0o755)
        self.assertIsNone(self.auto.select())

    def test_11_near_expiry_is_not_rejection(self):
        self.enable()
        self.change(expires_at=time.time()+120)
        self.server.errors["t3_thread_read"] = [401]
        self.auto.thread_status("target", 4)
        self.assertNotEqual(health.read(self.root)["breaker"]["reason"], "sign-in rejected")
        self.maintain()
        self.assertEqual(len(self.server.tokens), 2)

    def test_12_failed_first_enable_preserves_staged_sign_in(self):
        self.server.fail_revoke = True
        self.server.override = "read-only"
        save = settings.save

        def fail(path, data):
            if path.name == auth.CURRENT:
                raise OSError
            save(path, data)

        with patch.object(settings, "save", fail):
            for _ in range(2):
                with self.assertRaisesRegex(T3Error, "not cleaned up"):
                    self.enable()
        self.assertEqual(len(self.server.tokens), 1)
        self.assertTrue((self.root / auth.NEXT).exists())
        self.assertFalse(settings.machine(self.root)["enabled"])
        self.server.fail_revoke = False
        self.server.override = None
        self.enable()
        self.assertTrue(self.server.tokens[0] in self.server.revoked)

    def test_14_remote_manual(self):
        # Keep the advertised HTTPS origin. Substitute only the connection to
        # avoid test certificates or a network dependency.
        local = self.server.base
        self.server.base = "https://remote.example"
        self.server.url = self.server.base + "/mcp"
        connect = mcp.http.client.HTTPConnection

        def loopback(host, port):
            if host != "remote.example":
                raise AssertionError
            return connect("127.0.0.1", self.server.server_port)

        with patch.dict(os.environ, PATH=""), patch("sys.stdin", StringIO("pair-private\n")), \
                patch.object(mcp.http.client, "HTTPSConnection", loopback):
            self.enable("--pairing", "manual", "--code", "-")
            self.assertNotEqual(settings.machine(self.root)["url"], local+"/mcp")
            self.assertFalse(auth.load_metadata(self.root)["current"]["cli_present"])

    def test_16_enable_write_failures(self):
        self.enable()
        before = auth.load_metadata(self.root)
        old = settings.machine(self.root)
        save = settings.save
        for name in ("config.jsonc", auth.CURRENT):
            def fail(path, data):
                if path.name == name:
                    raise OSError
                save(path, data)

            with patch.object(settings, "save", fail), self.assertRaises(T3Error):
                self.run_command("enable", "--access", "auto")
            self.assertEqual(auth.load_metadata(self.root), before)
            self.assertEqual(settings.machine(self.root), old)
            self.assertTrue(self.server.tokens[-1] in self.server.revoked)

    def test_18_outside_and_invalid_project(self):
        for error in (ValueError("unregistered"), ValueError("invalid runtime")):
            out = StringIO()
            with patch.object(cli.projects, "resolve", side_effect=error), \
                    patch.object(cli, "Host", side_effect=AssertionError), redirect_stdout(out):
                self.assertEqual(cli.main(["t3", "status", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["command"], "t3")
        self.assertFalse(self.root.exists())

    def test_12_malformed_lifetime_discards_new_sign_in(self):
        authorize = auth.authorize

        def malformed(*args):
            reply = authorize(*args)
            del reply["expires_in"]
            return reply

        with patch.object(auth, "authorize", malformed):
            for self.server.fail_revoke in (False, True):
                with self.assertRaisesRegex(T3Error, "lifetime"):
                    self.enable()
        self.assertTrue(self.server.tokens[0] in self.server.revoked)
        self.assertEqual(auth.load_metadata(self.root)["retired"], 1)
        self.assertFalse(settings.machine(self.root)["enabled"])

    def test_12_temporary_session_cleanup_is_advisory(self):
        run = auth.cli

        def fail_cleanup(deadline, *args):
            if args[:3] == ("auth", "session", "revoke"):
                raise T3Error("T3 unavailable")
            return run(deadline, *args)

        with patch.object(auth, "cli", fail_cleanup):
            _, warnings = self.run_command("enable", "--url", self.server.url)
        self.assertIn("expires in 5 min", warnings[0])
        self.assertIsNotNone(self.auto.select())

    def test_03_failed_confirmation_breaker_warns_without_cache(self):
        self.enable()
        os.environ["TEST_MODE"] = "deleted"
        with patch.object(auth, "cli", side_effect=T3Error()), self.assertRaises(T3Error):
            self.auto.thread_status("target", 4)
        self.assertIn("environment confirmation failed", self.auto.health()[0])

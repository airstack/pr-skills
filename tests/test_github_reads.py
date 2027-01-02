"""Offline poll transport. No GitHub login or external connection."""

from email.message import Message
from http.client import RemoteDisconnected
import json
import os
from pathlib import Path
import secrets
import signal
import ssl
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from aos.adapters.github import APIError, Github, Missing, READY, Rejected, ServerError, conditional, validator
from tests.test_providers import Replay


REPO = "repos/sample/project"


def reply(status=200, body=b"{}", **headers):
    response = MagicMock(status=status, headers=Message())
    response.__enter__.return_value = response
    response.read.return_value = body
    for name, value in headers.items():
        response.headers[name] = value
    response.getheader = response.headers.get
    return response


class PollReads(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, GH_CONFIG_DIR=str(self.root), clear=True))
        self.token = secrets.token_hex().encode()
        self.run = self.enterContext(patch("subprocess.run"))
        self.run.return_value = subprocess.CompletedProcess([], 0, self.token + b"\n", b"")
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.gh = self.enterContext(patch("aos.adapters.github_reads.api", return_value={"fallback": True}))
        self.adapter = Github(None)
        self.poll = self.adapter.bounded(time.monotonic() + 30)
        self.read = self.poll.client

    def test_job(self):
        replay = Replay(self.root / "rows")
        source = SimpleNamespace(topic="pr:sample/project#12", number=12, repo="sample/project",
                                 repo_id=101, key="key", bots=[], account="")

        def send(method, path, body, fields):
            self.assertEqual(fields["Authorization"], b"token " + self.token)
            self.assertEqual(fields["Accept"], "*/*")
            self.assertEqual(fields["X-GitHub-Api-Version"], "2022-11-28")
            self.assertEqual(fields["User-Agent"], "AOS")
            self.assertNotIn("Accept-Encoding", fields)
            if method == "POST":
                self.assertEqual(path, "/graphql")
                self.assertTrue(json.loads(body)["query"].startswith("query("))
            data = replay(path[1:], method)
            self.conn.getresponse.return_value = reply(body=json.dumps(data).encode())

        self.conn.request.side_effect = send
        page = self.poll.pull(source)
        self.assertIn("closing", page.cursor)
        self.assertNotIn(self.token.decode(), repr(page))
        self.poll.train(source, dict(head="a" * 40, target="main", merged_at=1))
        self.adapter.bounded(time.monotonic() + 10).summaries([source])
        self.assertEqual(replay.calls.count("graphql"), 2)
        self.assertTrue(any("/commits/" in path for path in replay.calls))
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], ["gh", "auth", "token", "--hostname", "github.com", "--no-refresh"])
        self.assertNotIn("env", self.run.call_args.kwargs)
        self.assertEqual(self.run.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.https.assert_called_once()
        self.assertEqual(self.https.call_args.args, ("api.github.com",))
        self.assertNotIn("context", self.https.call_args.kwargs)
        self.gh.assert_not_called()

    def test_writes_and_accounts(self):
        for method in ("POST", "PATCH", "PUT", "DELETE"):
            self.read(REPO, method, {})
        self.read("graphql", "POST", {"query": READY})
        self.read("graphql", "POST", {"query": "query(){a} mutation {b}"})
        self.poll.action_client("reviewer", True)(REPO)
        self.assertEqual(self.gh.call_count, 7)
        self.assertEqual(self.gh.call_args.kwargs["account"], "reviewer")
        self.run.assert_not_called()
        self.https.assert_not_called()

    def test_routing(self):
        for key in ("HTTPS_PROXY", "http_proxy", "ALL_PROXY", "GH_HOST"):
            with patch.dict(os.environ, {key: "elsewhere"}):
                Github(None).bounded(time.monotonic() + 5).client(REPO)
        for name, config in (("config.yml", "http_unix_socket: /tmp/example"),
                             ("hosts.yml", "github.com:\n    api_host: example.invalid")):
            path = self.root / name
            path.write_text(config)
            Github(None).bounded(time.monotonic() + 5).client(REPO)
            path.unlink()
        self.assertEqual(self.gh.call_count, 6)
        self.run.assert_not_called()
        self.https.assert_not_called()

    def test_ambiguous_routes(self):
        path = self.root / "config.yml"
        for config in ("http_unix_socket:\n  /tmp/socket", "api_host:\n  # comment\n  other",
                       '{value: "#", api_host: other}'):
            path.write_text(config)
            Github(None).bounded(time.monotonic() + 5).client(REPO)
        self.assertEqual(self.gh.call_count, 3)
        self.https.assert_not_called()
        path.write_text("http_unix_socket:\napi_host: ''")
        self.conn.getresponse.return_value = reply()
        self.read(REPO)
        self.https.assert_called_once()

    def test_late_connection_is_closed_without_sending(self):
        release = threading.Event()
        closed = threading.Event()
        self.conn.connect.side_effect = lambda: release.wait(3)
        self.conn.close.side_effect = closed.set
        try:
            self.assertTrue(self.read(REPO, timeout=0.4)["fallback"])
            self.assertGreater(self.gh.call_args.args[3], 0)
            self.assertLess(self.gh.call_args.args[3], 0.3)
            self.assertTrue(self.read(REPO)["fallback"])
        finally:
            release.set()
        self.assertTrue(closed.wait(1))
        self.conn.connect.assert_called_once()
        self.conn.request.assert_not_called()

    def test_failed_address_or_certificate_uses_gh(self):
        for error in (TimeoutError(), ssl.SSLCertVerificationError()):
            self.conn.connect.side_effect = error
            read = Github(None).bounded(time.monotonic() + 3).client
            self.assertTrue(read(REPO)["fallback"])
            self.assertTrue(read(REPO)["fallback"])
        self.assertEqual(self.conn.connect.call_count, 2)
        self.assertEqual(self.gh.call_count, 4)
        self.conn.request.assert_not_called()

    def test_partial_graphql_only_for_summaries(self):
        from aos.adapters.github import CLOSING, graphql

        sources = [SimpleNamespace(repo="sample/project", repo_id=101, number=i, key=i,
                                   topic=f"issue:sample/project#{i}") for i in (1, 2)]
        empty = dict(totalCount=0, nodes=[])
        row = dict(updatedAt="2026-01-01T00:00:00Z", title="Title", state="OPEN",
                   comments=empty, labels=empty)
        result = dict(data=dict(repository=dict(databaseId=101, t0=row, t1=row)),
                      errors=[dict(path=["repository", "t1"])])
        self.conn.getresponse.return_value = reply(body=json.dumps(result).encode())
        values = self.poll.summaries(sources)
        self.assertEqual(list(values), [1])
        self.assertTrue(values[1])
        with self.assertRaises(APIError):
            graphql(self.read, CLOSING, {}, 1)

    def test_unhandled_redirect_is_an_error(self):
        self.conn.getresponse.return_value = reply(300)
        with self.assertRaises(APIError):
            self.read(REPO)

    def test_scrubbed_reason(self):
        message = "Denied " + self.token.decode() + " https://private.invalid " + "x" * 300
        self.conn.getresponse.return_value = reply(403, json.dumps(dict(message=message)).encode())
        with self.assertRaises(APIError) as caught:
            self.read(REPO)
        detail = caught.exception.poll_diagnostic
        self.assertIn("HTTP 403 · Denied", detail)
        self.assertNotIn(self.token.decode(), detail)
        self.assertNotIn("private", detail)
        self.assertLessEqual(len(detail), 240)

    def test_no_login(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, b"", b"")
        self.read(REPO)
        self.read(REPO)
        self.run.assert_called_once()
        self.https.assert_not_called()
        self.assertEqual(self.gh.call_count, 2)

    def test_login_and_fallback_share_the_lease(self):
        now = [10.0]

        def login(*args, **kwargs):
            self.assertAlmostEqual(kwargs["timeout"], 0.95)
            now[0] += 0.4
            return subprocess.CompletedProcess([], 1, b"", b"")

        self.run.side_effect = login
        with patch("time.monotonic", side_effect=lambda: now[0]):
            self.adapter.bounded(11).client(REPO)
        self.assertAlmostEqual(self.gh.call_args.args[3], 0.55)

    def test_renew_with_gh(self):
        self.conn.getresponse.side_effect = [reply(401)]
        read = self.adapter.bounded(time.monotonic() + 1).client
        self.assertTrue(read(REPO)["fallback"])
        self.assertTrue(read(REPO)["fallback"])
        self.assertLess(self.gh.call_args.args[3], 1)
        self.assertNotIn(self.token.decode(), repr(self.gh.call_args_list))
        self.assertEqual(self.gh.call_count, 2)
        self.conn.request.assert_called_once()

    def test_refused_thread_uses_gh(self):
        with patch("threading.Thread.start", side_effect=RuntimeError):
            self.assertTrue(self.read(REPO)["fallback"])
        self.assertTrue(self.read(REPO)["fallback"])
        self.conn.connect.assert_not_called()

    def test_redirect_and_validators(self):
        date = "Thu, 01 Jan 2026 12:30:00 GMT"
        self.conn.getresponse.side_effect = [
            reply(301, Location="https://api.github.com/repositories/1?q=1"),
            reply(200, ETag='W/"abc"', Date=date), reply(304, b"", Date=date),
        ]
        metadata = {}
        self.read(REPO, response=metadata)
        self.assertEqual(self.conn.request.call_args.args[1], "/repositories/1?q=1")
        self.assertEqual(metadata, dict(etag='W/"abc"', github_date=date))
        saved = validator(REPO, dict(etag=metadata["etag"]))
        row, entry, clock = conditional(self.read, REPO, saved)
        self.assertIsNone(row)
        self.assertEqual(entry, saved)
        self.assertIsNotNone(clock)
        self.assertEqual(self.conn.request.call_args.args[3]["If-None-Match"], 'W/"abc"')

    def test_no_redirect_with_login_elsewhere(self):
        for location in ("//example.invalid", "http://api.github.com", "https://api.github.com@other"):
            self.conn.getresponse.return_value = reply(302, Location=location)
            with self.assertRaises(APIError):
                self.read(REPO)
        self.assertEqual(self.conn.request.call_count, 3)
        self.gh.assert_not_called()

    def test_errors(self):
        for status, error in ((404, Missing), (502, ServerError), (403, APIError), (200, APIError)):
            self.conn.getresponse.return_value = reply(status, b"invalid response")
            with self.assertRaises(error) as caught:
                self.read(REPO)
            self.assertNotIn("invalid response", caught.exception.poll_diagnostic)
        self.conn.request.side_effect = OSError(self.token.decode())
        with self.assertRaises(APIError) as caught:
            self.read(REPO)
        self.assertNotIn(self.token.decode(), caught.exception.poll_diagnostic)
        self.assertNotIn(self.token.decode(), str(caught.exception))

    def test_rate_limits(self):
        reset = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "200"}
        self.conn.getresponse.side_effect = [
            reply(403, **reset), reply(429), reply(403, **{"Retry-After": "4"}), reply(403, **reset),
        ]
        with patch("time.time", return_value=100):
            for until in (200, 160, 104):
                with self.assertRaises(APIError) as caught:
                    self.read(REPO)
                self.assertEqual(caught.exception.limited_until, until)
            with self.assertRaises(Rejected) as caught:
                self.read("graphql", "POST", dict(query="query($a:Int){a}"))
            self.assertIsNone(caught.exception.limited_until)

    def test_stale_connection_retries_once(self):
        self.conn.getresponse.side_effect = [
            reply(), RemoteDisconnected(), reply(), BrokenPipeError(), RemoteDisconnected(),
        ]
        self.read(REPO)
        self.read(REPO)
        with self.assertRaises(APIError):
            self.read(REPO)
        self.assertEqual(self.conn.request.call_count, 5)
        self.gh.assert_not_called()

    def test_whole_request_timeout(self):
        old = signal.getsignal(signal.SIGALRM)
        slow = reply()
        slow.read.side_effect = lambda: time.sleep(2)
        self.conn.getresponse.return_value = slow
        start = time.monotonic()
        with self.assertRaises(APIError):
            self.read(REPO, timeout=0.05)
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(signal.getsignal(signal.SIGALRM), old)
        self.conn.close.assert_called_once()
        self.gh.assert_not_called()

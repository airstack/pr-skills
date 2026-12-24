"""`aos seat trace` and the model lookup: what AOS sends to pr-telemetry and how it reads the answer."""

import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from aos.docs import when
from aos.host.cli import main
from aos.integrations.telemetry import transcripts
from tests.test_logging import LoggingCase

NATIVE = "00000001-0000-4000-8000-0000000000a1"
FAKE = """#!{python}
import json, os, sys, time
folder = os.path.dirname(os.path.abspath(__file__))
answer = json.load(open(folder + "/answer.json"))
json.dump(sys.argv[1:], open(folder + "/words.json", "w"))
time.sleep(answer.get("sleep", 0))
sys.stdout.write(answer.get("out", ""))
sys.stderr.write(answer.get("err", ""))
sys.exit(answer.get("code", 0))
"""


class Trace(LoggingCase):
    def setUp(self):
        super().setUp()
        self.bin = Path(self.root) / "fake-bin"
        self.bin.mkdir()
        tool = self.bin / "pr-telemetry"
        tool.write_text(FAKE.format(python=sys.executable))
        tool.chmod(0o755)
        self.enterContext(patch.dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                                     CLAUDE_CODE_SESSION_ID=NATIVE, CODEX_THREAD_ID="", CLAUDE_CODE_AGENT_ID=""))
        self.answer(out="report\n")

    def answer(self, **fields):
        (self.bin / "answer.json").write_text(json.dumps(fields))

    def words(self):
        return json.loads((self.bin / "words.json").read_text())

    def trace(self, *args, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["seat", "trace", *args]), status, err.getvalue())
        return out.getvalue() if status == 0 else err.getvalue()

    def seat(self, alias, role, *instances, retired=None):
        """Store a seat with one execution for each (native, agent), oldest first."""
        with self.db as db:
            db.execute("INSERT INTO seats(id,alias,role,retired) VALUES(?,?,?,?)", (alias, alias, role, retired))
            for generation, (native, agent) in enumerate(instances, 1):
                db.execute("INSERT INTO executions(seat,generation,instance) VALUES(?,?,?)",
                           (alias, generation, json.dumps(["m", "p", native, "", agent])))

    def test_own_session(self):
        self.assertEqual(self.trace(), "report\n")
        self.assertEqual(self.words(), ["transcript", "report", "claude", NATIVE, "--as", "aos seat trace", "--from", "1"])
        with patch.dict(os.environ, CLAUDE_CODE_AGENT_ID="a0b1"):
            self.trace("--from", "3", "--limit", "2", "--output")
        self.assertEqual(self.words()[2:4], ["claude", "a0b1"])
        self.assertEqual(self.words()[6:], ["--from", "3", "--limit", "2", "--parent", NATIVE, "--output"])
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="", CODEX_THREAD_ID="c1"):
            self.trace()
        self.assertEqual(self.words()[2:4], ["codex", "c1"])
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=""):
            self.assertIn("cannot tell which harness session", self.trace(status=7))

    def test_seat_facts(self):
        self.seat("@owner-9", "owner", ("s1", ""), ("s2", ""), ("s2", ""), ("s3", "a3"), retired=5)
        self.trace("@owner-9")
        self.assertEqual(self.words()[2:4], ["auto", "a3"])
        self.assertEqual(self.words()[8:], ["--parent", "s3", "--seat", "@owner-9", "--role", "owner", "--retired",
                                            "--older", "s2", "--older", "s1"])
        for sid in ("a3", "agent-a3"):
            self.trace("--session", sid)
            self.assertEqual(self.words()[2:4], ["auto", "a3"])
            self.assertEqual(self.words()[8:], ["--parent", "s3", "--seat", "@owner-9", "--role", "owner", "--retired"])
        self.trace("--session", "other")
        self.assertEqual(self.words()[8:], [])
        self.assertIn("Unknown seat @nobody", self.trace("@nobody", status=2))
        self.seat("@owner-8", "owner")
        self.assertIn("no harness session ID", self.trace("@owner-8", status=7))

    def test_answers(self):
        self.answer(out='{"version": 1, "id": "s", "extra": 2}')
        self.assertEqual(json.loads(self.trace("--json"))["result"]["id"], "s")
        self.assertEqual(self.words()[-1], "--json")
        for fields, args, status, text in (
            (dict(code=3, err="error: No transcript. [not_found]\n"), (), 7, "No transcript."),
            (dict(code=3, err="error: Has 2 calls. [out_of_range]\n"), (), 2, "Has 2 calls."),
            (dict(code=3, out='{"version": 1, "error": {"code": "not_found", "message": "No file."}}'), ("--json",), 7,
             "No file."),
            (dict(code=3, out='{"version": 1, "error": {"code": "new", "message": "Odd."}}'), ("--json",), 7, "Odd."),
            (dict(code=2, err="usage: ..."), (), 7, "Update pr-telemetry"),
            (dict(code=1, err="Traceback: private"), (), 7, "failed with exit 1"),
            (dict(out='{"version": 2}'), ("--json",), 7, "cannot read"),
            (dict(code=3, err="warning: private\nerror: No transcript. [not_found]\n"), (), 7, "No transcript."),
            (dict(code=3, err="private\n"), (), 7, "cannot read this session"),
            (dict(code=3, out='{"version": 1, "error": {"code": [], "message": "private"}}'), ("--json",), 7,
             "cannot read this session"),
            (dict(code=3, out='{"version": 1, "error": "private"}'), ("--json",), 7, "cannot read this session"),
            (dict(out="[]"), ("--json",), 7, "cannot read"),
            (dict(out="no json"), ("--json",), 7, "cannot read"),
        ):
            with self.subTest(fields=fields):
                self.answer(**fields)
                message = self.trace(*args, status=status)
                self.assertIn(text, message)
                self.assertNotIn("private", message)

    def test_options_never_reach_the_tool(self):
        for args in (("--session", "x", "@a"), ("--from", "0"), ("--limit", "0"), ("--session=-x",)):
            self.trace(*args, status=2)
        self.assertFalse((self.bin / "words.json").exists())

    def test_missing_tool(self):
        with patch.object(transcripts.shutil, "which", return_value=None):
            self.assertIn("needs pr-telemetry", self.trace(status=7))
            self.assertEqual(when.session_model(), "")

    def test_slow_report(self):
        self.answer(sleep=5)
        with patch.object(transcripts, "REPORT_SECONDS", 0.2):
            self.assertIn("did not answer", self.trace(status=7))

    def test_model(self):
        self.answer(out='{"version": 1, "model": "claude-opus-5-6"}')
        self.assertEqual(when.session_model(), "claude-opus-5-6")
        self.assertEqual(self.words(), ["transcript", "model", "claude", NATIVE, "--json"])
        self.assertEqual(when.Setup().condition("model.opus"), True)
        self.assertEqual(when.Setup().condition("model.sonnet"), False)
        with patch.dict(os.environ, CLAUDE_CODE_AGENT_ID="a0b1"):
            when.session_model()
        self.assertEqual(self.words(), ["transcript", "model", "claude", "a0b1", "--parent", NATIVE, "--json"])

    def test_every_model_failure_is_unknown(self):
        for fields in (dict(out='{"version": 1, "model": null}'), dict(out='{"version": 2, "model": "x"}'), dict(out="[]"),
                       dict(out="x"), dict(out=""), dict(code=2), dict(code=3, out='{"version": 1, "error": {}}'),
                       dict(out='{"version": 1, "model": 5}'), dict(out='{"version": true, "model": "x"}'),
                       dict(out='{"a":' * 100000), dict(out='{"version": 1, "model": "x"' + " " * 5000 + "}")):
            with self.subTest(fields=fields):
                self.answer(**fields)
                self.assertEqual(when.session_model(), "")
        with patch.dict(os.environ, CODEX_THREAD_ID="c1"), patch.object(when, "harness", return_value="") as nearest:
            self.answer(out='{"version": 1, "model": "x"}')
            self.assertEqual(when.session_model(), "")
            nearest.return_value = "codex"
            self.assertEqual(when.session_model(), "x")
            self.assertEqual(self.words()[2:4], ["codex", "c1"])
        self.answer(sleep=5, out='{"version": 1, "model": "x"}')
        started = time.monotonic()
        with patch.object(transcripts, "MODEL_SECONDS", 0.2):
            self.assertEqual(when.session_model(), "")
        self.assertLess(time.monotonic() - started, 3)
        self.answer()
        self.assertIsNone(when.Setup().condition("model.opus or model.sonnet"))
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=""):
            self.assertEqual(when.session_model(), "")

    def test_a_timeout_ends_the_children_of_a_wrapper(self):
        tool = self.bin / "pr-telemetry"
        tool.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {self.bin}/child\nwait\n")
        with patch.object(transcripts, "MODEL_SECONDS", 0.5):
            self.assertEqual(when.session_model(), "")
        child = int((self.bin / "child").read_text())
        for _ in range(100):
            try:
                os.kill(child, 0)
                # A killed child stays as a zombie until init collects it.
                if ") Z" in Path(f"/proc/{child}/stat").read_text():
                    return
            except ProcessLookupError:
                return
            except FileNotFoundError:
                # It ended after the signal check, or this system has no /proc. Check again.
                pass
            time.sleep(0.02)
        self.fail("the child is still alive")

    def test_lazy_import(self):
        probe = """
import sys
from aos.host.cli import installed_commands
import aos.host.services, aos.adapters.harness
assert "seat trace" in installed_commands().parsers
assert "aos.integrations.telemetry.transcripts" not in sys.modules
"""
        subprocess.run([sys.executable, "-c", probe], check=True)

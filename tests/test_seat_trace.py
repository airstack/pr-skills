"""`aos seat trace`: facts, page size and sources of the compact session view."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from aos.adapters import transcripts
from aos.core import Failure
from aos.host.cli import main
from aos.observe import trace
from tests.test_logging import LoggingCase

FIXTURE = Path(__file__).with_name("fixtures") / "seat-trace"
CLAUDE = "00000001-0000-4000-8000-0000000000a1"
CODEX = "00000002-0000-4000-8000-0000000000c1"


def bash(n, command, output="ok", batch=None):
    at = f"2026-12-22T10:{n // 60 % 60:02}:{n % 60:02}.000Z"
    call = dict(type="tool_use", id=f"t{n}", name="Bash", input=dict(command=command))
    return [dict(type="assistant", timestamp=at, cwd="/w", message=dict(id=batch or f"m{n}", content=[call])),
            dict(type="user", timestamp=at, cwd="/w",
                 message=dict(content=[dict(type="tool_result", tool_use_id=f"t{n}", content=output)]))]


class Trace(LoggingCase):
    def setUp(self):
        super().setUp()
        env = dict(CLAUDE_CONFIG_DIR=str(FIXTURE / "claude"), CODEX_HOME=str(FIXTURE / "codex"),
                   CLAUDE_CODE_SESSION_ID="", CODEX_THREAD_ID="", CLAUDE_CODE_AGENT_ID="")
        self.enterContext(patch.dict(os.environ, env))

    def text(self, *args, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["seat", "trace", *args]), status, err.getvalue())
        return out.getvalue() if status == 0 else err.getvalue()

    def write(self, rows, sid="big"):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "projects/-w" / f"{sid}.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.enterContext(patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(root)))

    def test_injected_guides_in_old_and_new_sessions(self):
        for label in ("Source: @guide · pr:guide.md", "<!-- aos:source pr:guide.md -->"):
            step = dict(output=label, tool="Bash", command="aos seat start director")
            trace.digest(step)
            trace.inspect(step, {})
            self.assertIn(("pr:guide.md", "seat start"), step["reads"])

    def test_claude_session(self):
        text = self.text("--session", CLAUDE)
        head, notes, calls = text.split("\n\n")
        self.assertIn("@director-1 · director · claude-opus-5-6 (medium) · Claude Code", head)
        self.assertIn("lasted 1:01:43 · turns 2", head)
        self.assertIn("Tool calls 9: Bash 6, Skill 1, Agent 1, Read 1", head)
        self.assertIn("AOS calls 6 · --help calls 1", head)
        self.assertIn("context at the end 52.5K tokens", head)
        for note in (
            "- Read 2 times: pr:protocol.md in #2 (seat start), #2",
            "- Read 3 times: pr:board.md in #2, #5 (14,62p), #9 (10+5)",
            "- Output over the harness limit: #2 36.1K saved to b0start.txt, mentioned in #3, #4",
            "- sleep before aos inbox --wait: #8",
            "- Failed calls: #5 exit 7, #6 aos failed",
        ):
            self.assertIn(note, notes)
        for line in (
            r"  1 ┌  0:02  Skill +1\.0K  pr-director",
            r"  2 └  0:03  Bash +36\.1K  \[saved\] ▸aos seat start director; .*▸aos read pr:board\.md",
            r"  3 ┌  0:06 .*sed -n '1,300p' tool-results/b0start\.txt",
            r"  4 └  0:06 ",
            r"  8    0:22 .*\[background\] sleep 2; ▸aos inbox --wait",
            r"-- turn 2 · 1:01:40 · Background command",
            r"End: 9 calls\.",
        ):
            self.assertRegex(calls, "(?m)^" + line)

    def test_repeated_rows_and_side_chains(self):
        s = trace.analyze(transcripts.locate(CLAUDE))
        self.assertEqual([x["n"] for x in s["calls"]], list(range(1, 10)))
        self.assertNotIn("echo hidden", self.text("--session", CLAUDE))
        for sid in ("a0b1", "agent-a0b1"):
            self.assertIn("cat notes.md", self.text("--session", sid))

    def test_codex_session(self):
        text = self.text("--session", CODEX, "--output")
        self.assertIn("@reviewer-2 · reviewer · gpt-6.3-astra (medium) · Codex", text)
        self.assertIn("Tool calls 4: shell 3, delegate_task 1", text)
        self.assertIn("context at the end 31.5K tokens", text)
        self.assertIn("- Read 2 times: ./docs/guide.md in #2, #3", text)
        self.assertIn("- Output cut by the harness: #3", text)
        self.assertRegex(text, r"(?m)^  1 ┌ .*▸aos seat start reviewer$")
        self.assertRegex(text, r"(?m)^  2 └ .*cat docs/guide.md \| head -20\n +→ guide$")
        self.assertRegex(text, r"(?m)^  3    .*12\.0K  \[cut\] \[exit 1\] cat docs/guide.md; rg needle$")
        # A direct tool call has no completed item. It must still appear.
        self.assertRegex(text, r"(?m)^  4    .*delegate_task .*Second reader · Read it$")

    def test_secrets(self):
        for args in ((), ("--output",), ("--json",), ("--output", "--json")):
            text = self.text("--session", CLAUDE, *args)
            self.assertIn("<secret>", text)
            self.assertNotIn("abcdef0123456789", text)
            self.assertNotIn("hunter2", text)

    def test_option_secrets(self):
        self.write(bash(1, "client --token 'privateValue123'", "client --api-key privateValue123"))
        for args in ((), ("--json",)):
            text = self.text("--session", "big", "--output", *args)
            self.assertNotIn("privateValue123", text)
            self.assertIn("<secret>", text)

    def test_codex_fork_keeps_its_session(self):
        path = transcripts.locate(CODEX)
        rows = path.read_text().splitlines()
        parent = json.loads(rows[0])
        parent["payload"]["id"] = "parent"
        rows.insert(1, json.dumps(parent))
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / path.name
            copy.write_text("\n".join(rows))
            with patch.object(transcripts, "locate", return_value=copy):
                text = self.text("--session", CODEX, "--limit", "1")
                self.assertIn(f"Next: aos seat trace --session {CODEX} --from 2", text)

    def test_replayed_codex_items(self):
        path = transcripts.locate(CODEX)
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / path.name
            copy.write_bytes(path.read_bytes() * 2)
            original, replay = trace.analyze(path), trace.analyze(copy)
            for k in ("calls", "turns", "received", "notes"):
                self.assertEqual(original[k], replay[k])

    def test_oversized_header(self):
        rows = bash(1, "echo one") + bash(2, "echo two")
        rows[0]["message"]["model"] = "m" * 13000
        self.write(rows)
        text = self.text("--session", "big", "--limit", "1")
        self.assertLessEqual(len(text), trace.PAGE)
        self.assertIn("echo one", text)
        self.assertIn("Next: aos seat trace --session big --from 2", text)

    def test_secret_at_the_cut(self):
        self.write(bash(1, "echo " + "a" * 135 + " ghp_" + "B" * 30))
        text = self.text("--session", "big")
        self.assertNotIn("ghp_", text)
        self.assertNotIn("BB", text)

    def test_pages(self):
        rows = [r for n in range(1, 401) for r in bash(n, f"echo {n} " + "word " * 40)]
        self.write(rows)
        text = self.text("--session", "big")
        seen, pages = [], 0
        while True:
            pages += 1
            self.assertLessEqual(len(text), trace.PAGE)
            seen += map(int, re.findall(r"(?m)^ *(\d+) .*  Bash ", text))
            last = text.rstrip("\n").rsplit("\n", 1)[-1]
            if last.startswith("End:"):
                break
            command = re.fullmatch(r"Next: aos seat trace (--session big --from (\d+))  \(calls \2-400\)", last)
            self.assertEqual(int(command[2]), seen[-1] + 1)
            text = self.text(*command[1].split())
        self.assertEqual(seen, list(range(1, 401)))
        self.assertGreater(pages, 2)

    def test_limit_keeps_options(self):
        text = self.text("--session", CLAUDE, "--limit", "2", "--output")
        self.assertTrue(text.endswith(f"Next: aos seat trace --session {CLAUDE} --from 3 --limit 2 --output  (calls 3-9)\n"))
        data = json.loads(self.text("--session", CLAUDE, "--limit", "2", "--json"))["result"]
        self.assertEqual([c["call"] for c in data["calls"]], [1, 2])
        self.assertEqual(data["next"], f"aos seat trace --session {CLAUDE} --from 3 --limit 2 --json")
        self.assertEqual(data["notes"]["sleep_before_wait"], [8])
        self.assertEqual(data["notes"]["saved_outputs"][0]["mentions"], [3, 4])

    def test_many_notes_fit_one_page(self):
        rows, n = [], 0
        for name in range(60):
            for _ in range(20):
                n += 1
                rows += bash(n, f"cat {'long-directory/' * 9}file{name}.txt", "Exit code 1")
        self.write(rows)
        text = self.text("--session", "big")
        self.assertLessEqual(len(text), trace.PAGE)
        self.assertIn("52 more files", text)
        self.assertRegex(text, r"(?m)^  1 ")

    def test_seat_sessions(self):
        self.people["a"] = replace(self.people["a"], native=CLAUDE)
        alias = self.run_as("a", "seat", "start", "director").split()[0]
        before = self.row("SELECT last_seen,(SELECT count(*) FROM executions) FROM seats WHERE alias=?", alias)
        high = self.row("SELECT seq FROM project")
        with patch("aos.host.sync.ensure") as ensure, patch("aos.host.reach.deliver") as deliver:
            text = self.text(alias)
            self.assertIn(f"Session {CLAUDE}", text)
            self.assertTrue(text.startswith(f"{alias} · director · "))
            self.assertTrue(self.text("--session", CLAUDE).startswith(f"{alias} · director · "))
            ensure.assert_not_called()
            deliver.assert_not_called()
        after = self.row("SELECT last_seen,(SELECT count(*) FROM executions) FROM seats WHERE alias=?", alias)
        self.assertEqual(tuple(before), tuple(after))
        self.assertEqual(tuple(high), tuple(self.row("SELECT seq FROM project")))
        seat = self.row("SELECT id FROM seats WHERE alias=?", alias)[0]
        newer = replace(self.people["a"], native=CODEX)
        self.db.execute("INSERT INTO executions(seat,generation,instance) VALUES(?,2,?)", (seat, newer.key))
        text = self.text(alias)
        self.assertIn(f"Session {CODEX}", text)
        self.assertIn(f"Older sessions of {alias}: {CLAUDE}", text)

    def test_retired_seat_is_read_only(self):
        self.people["a"] = replace(self.people["a"], native=CLAUDE)
        alias = self.run_as("a", "seat", "start", "director").split()[0]
        self.run_as("a", "seat", "retire")
        with patch("aos.core.store.Store._begin") as lock, patch("socket.socket.connect") as connect:
            self.assertIn(f"{alias} (retired)", self.text(alias))
            self.assertTrue(json.loads(self.text("--session", CLAUDE, "--json"))["result"]["retired"])
            lock.assert_not_called()
            connect.assert_not_called()

    def test_own_session(self):
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=CLAUDE):
            self.assertIn(f"Session {CLAUDE}", self.text())
            with patch.dict(os.environ, CLAUDE_CODE_AGENT_ID="a0b1"):
                self.assertIn("Session agent-a0b1", self.text())
        self.assertIn("gives no session ID", self.text(status=7))

    def test_running_call(self):
        self.write(bash(1, "aos read @landing") + bash(2, ".aos/aos seat trace")[:1])
        self.assertRegex(self.text("--session", "big"), r"(?m)^  2 .*\[no result\] ▸aos seat trace$")

    def test_refusals(self):
        self.assertIn("Unknown seat @nobody-1", self.text("@nobody-1", status=2))
        self.assertIn("No local Claude Code or Codex transcript", self.text("--session", "missing", status=7))
        self.assertIn("Expected a harness session ID", self.text("--session", "../*", status=2))
        self.assertIn("This session has 9 tool calls", self.text("--session", CLAUDE, "--from", "10", status=2))
        self.assertIn("not both", self.text("@a-1", "--session", CLAUDE, status=2))
        with self.assertRaisesRegex(Failure, "UNSUPPORTED") as refused:
            transcripts.locate("x", "other")
        self.assertIn("cannot read transcripts of harness other", refused.exception.details["message"])

    def test_group_help_and_memory(self):
        self.layers["runtime"]["memory"] = dict(enabled=True, retention_days=30)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            self.assertEqual(main(["seat", "--help"]), 0)
        self.assertIn("seat trace  Show tool calls", out.getvalue())
        self.assertIn("Tool calls 9", self.text("--session", CLAUDE))

    def test_help(self):
        text = self.text("--help")
        for part in ("Columns: call number, time since the start", "[saved]", "▸aos", "--from N"):
            self.assertIn(part, text)


class Parsing(unittest.TestCase):
    def test_launcher_forms(self):
        for command in (
            ".aos/aos inbox", "/home/x/repo/.aos/aos inbox", 'A=.aos/aos; $A inbox', 'A="/r/.aos/aos"\n"$A" inbox',
            '"$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos" inbox',
            "cd /r && timeout 60 .aos/aos inbox", "for i in 1; do .aos/aos inbox; done",
        ):
            step = transcripts.tool(0, "Bash", command)
            trace.inspect(step, {})
            self.assertEqual(step["aos"], [["inbox"]], command)

    def test_reads(self):
        def reads(command):
            step = transcripts.tool(0, "Bash", command) | dict(cwd="/w")
            trace.inspect(step, {})
            return step["reads"]

        self.assertEqual(reads("sed -n '1,9p' a.py | head -80"), [("/w/a.py", "1,9p")])
        self.assertEqual(reads("cd sub && cat a.py ../b.py 2>/dev/null"), [("/w/sub/a.py", ""), ("/w/b.py", "")])
        self.assertEqual(reads("cat .claude/skills/pr-owner/SKILL.md"), [("pr-owner/SKILL.md", "")])
        self.assertEqual(reads("aos read 'pr:landing.md#when-it-stops' docs/a.md:3-9"),
                         [("pr:landing.md", "#when-it-stops"), ("/w/docs/a.md", "3-9")])
        for command in ("sed -i s/a/b/ a.py", "cat > a.py <<'EOF'\ncat b.py\nEOF", "echo 'cat a.py'", "cat $f"):
            self.assertEqual(reads(command), [], command)
        reads('cat "open quote')  # Best effort, but never an error.

    def test_alias_and_path_are_one_guide(self):
        aliases = {}
        step = transcripts.tool(0, "Bash", "aos read @landing") | dict(
            output="==> /w/.agents/skills/pr-protocol/landing.md (lines 1-9 of 9)\n1 | x")
        trace.digest(step)
        trace.inspect(step, aliases)
        self.assertEqual(aliases, {"@landing": "pr:landing.md"})

    def test_large_file(self):
        """A 50 MB file with 5,000 calls. The bound is loose on purpose."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "big.jsonl"
            filler = json.dumps(dict(type="api-request-blob", data="x" * 5000)) + "\n"
            with path.open("w") as f:
                for n in range(5000):
                    f.write(filler)
                    f.writelines(json.dumps(r) + "\n" for r in bash(n, f"cat file{n % 50}.txt", "y" * 5000))
            self.assertGreater(path.stat().st_size, 50e6)
            started = time.monotonic()
            self.assertEqual(len(trace.analyze(path)["calls"]), 5000)
            self.assertLess(time.monotonic() - started, 15)

    def test_lazy_import(self):
        probe = """
import sys
from aos.host.cli import installed_commands
import aos.host.services, aos.adapters.harness
assert "seat trace" in installed_commands().parsers
loaded = {"aos.observe.trace", "aos.adapters.transcripts", "aos.adapters.redact"} & sys.modules.keys()
assert not loaded, loaded
"""
        subprocess.run([sys.executable, "-c", probe], check=True)

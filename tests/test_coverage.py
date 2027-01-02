"""Keep the dispatch surface and the command log in sync."""
import json
import time
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

import aos
from aos.host.catalog import DOCUMENT_READ, DOCUMENTS, EARLY_COMMANDS, UNLOGGED
from aos.host.cli import installed_commands, main
from aos.observe import log, reader
from tests.test_logging import LoggingCase


# Exercise refusal paths without contacting a provider.
CASES = {
    "ack": ("ack --invalid", 2),
    "board assign": ("board assign --invalid", 2),
    "board complete": ("board complete --invalid", 2),
    "board decide": ("board decide --invalid", 2),
    "board defer": ("board defer --invalid", 2),
    "board drain": ("board drain --invalid", 2),
    "board hold": ("board hold --invalid", 2),
    "board init": ("board init --invalid", 2),
    "board pause": ("board pause --invalid", 2),
    "board plan": ("board plan --invalid", 2),
    "board priority": ("board priority --invalid", 2),
    "board release": ("board release --invalid", 2),
    "board resume": ("board resume --invalid", 2),
    "board withdraw": ("board withdraw --invalid", 2),
    "config": ("config", 0),
    "events log": ("events log", 0),
    "events read": ("events read", 0),
    "events status": ("events status", 0),
    "events summary": ("events summary", 0),
    "fixture ack": ("fixture ack --invalid", 2),
    "fixture claim": ("fixture claim --invalid", 2),
    "fixture send": ("fixture send --invalid", 2),
    "fixture snapshot": ("fixture snapshot --invalid", 2),
    "inbox": ("inbox", 0),
    "inbox --wait": ("inbox --wait --timeout 0", 0),
    "inbox ask": ("inbox ask --invalid", 2),
    "inbox attachment": ("inbox attachment --invalid", 2),
    "inbox edit": ("inbox edit --invalid", 2),
    "inbox follow": ("inbox follow --invalid", 2),
    "inbox list": ("inbox list --invalid", 2),
    "inbox read": ("inbox read --invalid", 2),
    "inbox reply": ("inbox reply --invalid", 2),
    "inbox resolve": ("inbox resolve --invalid", 2),
    "inbox send": ("inbox send --invalid", 2),
    "inbox unfollow": ("inbox unfollow --invalid", 2),
    "issue claim": ("issue claim --invalid", 2),
    "issue list": ("issue list --invalid", 2),
    "issue triage": ("issue triage --invalid", 2),
    "issue view": ("issue view --invalid", 2),
    "pr approve": ("pr approve --invalid", 2),
    "pr claim": ("pr claim --invalid", 2),
    "pr create": ("pr create --invalid", 2),
    "pr diff": ("pr diff --invalid", 2),
    "pr export": ("pr export --invalid", 2),
    "pr link-issues": ("pr link-issues --invalid", 2),
    "pr merge": ("pr merge --invalid", 2),
    "pr ready": ("pr ready --invalid", 2),
    "pr request-changes": ("pr request-changes --invalid", 2),
    "pr review": ("pr review --invalid", 2),
    "pr tests": ("pr tests --invalid", 2),
    "pr tests publish": ("pr tests publish --invalid", 2),
    "read": ("read --dirs", 0),
    **{cmd: (cmd + " --invalid", 2) for cmd in ("docs list", "docs check", "memory", "memory list", "memory read", "memory write", "memory delete", "report session")},
    "report": ("report --invalid", 2),
    "seat list": ("seat list", 0),
    "seat protocol": ("seat protocol --invalid", 2),
    "seat retire": ("seat retire --invalid", 2),
    "seat start": ("seat start --invalid", 2),
    "seat takeover": ("seat takeover --invalid", 2),
    "seat trace": ("seat trace --invalid", 2),
    "t3": ("t3 --invalid", 2),
}


class Coverage(LoggingCase):
    def check_paths(self, registry):
        paths = set(registry.commands) | set(EARLY_COMMANDS) | set(UNLOGGED) | {DOCUMENT_READ, *DOCUMENTS}
        self.assertEqual(set(CASES) | set(UNLOGGED), paths)
        self.assertFalse(CASES.keys() & UNLOGGED.keys())

    def test_paths(self):
        registry = installed_commands()
        self.check_paths(registry)
        self.assertTrue({"git", "gh"} <= UNLOGGED.keys())
        registry.commands["dummy plugin"] = None
        with self.assertRaisesRegex(AssertionError, "dummy plugin"):
            self.check_paths(registry)

    def test_commands(self):
        for level in ("off", "debug"):
            self.layers["runtime"]["log"]["level"] = level
            for path, (args, status) in CASES.items():
                with self.subTest(path=path, level=level):
                    before = log.read(self.root, True)
                    out, err = StringIO(), StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        rc = main([*args.split(), "--json"])
                    self.assertEqual(rc, status)
                    rows = log.read(self.root, True)
                    self.assertIsNone(aos.trace)
                    self.assertNotIn("[aos:call:", err.getvalue())
                    payload = json.loads(err.getvalue() if rc else out.getvalue())
                    if level == "off":
                        self.assertNotIn("call", payload)
                        self.assertEqual(rows, before)
                        continue
                    previous = {row["call"] for row in before}
                    added = [row for row in rows if row["call"] not in previous]
                    command, = [r for r in added if r["kind"] == "command"]
                    self.assertEqual(command["call"], payload["call"])
                    self.assertEqual((command["command"], command["exit"]), (path, rc))
                    starts = [r for r in added if r["kind"] == "command.start"]
                    self.assertLessEqual(len(starts), int(command["mode"] == "wait"))
                    self.assertEqual({r["call"] for r in added}, {command["call"]})
                    history = reader.page(self.root, call=command["call"])
                    self.assertEqual(len(history["events"]), command["events"])

    def test_trace_cap(self):
        trace = log.Invocation(self.layers, time.monotonic(), "config", "read")
        trace.level = "trace"
        for _ in range(257):
            trace.step("wait.arm", trace.ready)
        self.assertEqual((len(trace.steps), trace.dropped), (256, 1))
        trace.finish([], 0, "OK")
        row, = log.read(self.root, True, kind="command")
        self.assertEqual(row["steps_dropped"], 1)

    def test_refusals(self):
        for args in (["ack", "--invalid"], ["unknown"]):
            self.cli(*args, status=2)
        rows = log.read(self.root, True)
        self.assertEqual([(r["code"], r["level"]) for r in rows], [("USAGE", "error")] * 2)

    def test_replaced_execution(self):
        self.run_as("a", "seat", "start", "owner")
        self.run_as("b", "seat", "takeover", self.alias("a"))
        self.cli("ack", "m1", status=4)
        row, = log.read(self.root, True)
        self.assertEqual((row["level"], row["code"]), ("warn", "FENCED"))

    def test_help(self):
        import os
        from unittest.mock import patch

        sid = "00000001-0000-4000-8000-000000000000"
        self.enterContext(patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=sid))
        self.layers["runtime"]["telemetry"] = dict(enabled=True, tag="test")
        self.layers["runtime"]["log"]["level"] = "info"
        for flag in ("-h", "--help"):
            with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
                self.assertEqual(main([flag]), 0)
            nouns = {p.split()[0] for p in installed_commands().parsers}
            nouns.update({"git", "gh", "setup", "docs", "doctor", "read", "serve", "link", *EARLY_COMMANDS})
            self.assertIn("Commands: project init, project restore, " + ", ".join(sorted(nouns)) + ".", out.getvalue())
        inbox = self.cli("inbox", "-h")["result"]
        self.assertIn("inbox --wait  Block until mail or news arrives.", inbox)
        self.assertIn("inbox attachment", inbox)
        self.assertIn("pr tests publish", self.cli("pr", "tests", "--help")["result"])
        self.assertIn("report session", self.cli("report", "-h")["result"])
        self.assertIn("memory write", self.cli("memory", "--help")["result"])
        wait = self.cli("inbox", "--wait", "--help")["result"]
        for text in ("Block until mail or news arrives.", "--timeout", "--batch-window", "--takeover"):
            self.assertIn(text, wait)
        self.cli("pr", "approve", "-h")
        rows = log.read(self.root, True)
        self.assertCountEqual([r["command"] for r in rows], ["--help"] * 2 + [
            "inbox", "pr tests", "report", "memory", "inbox --wait", "pr approve",
        ])
        for r in rows:
            self.assertIn("--help", r["flags"])
            self.assertEqual(r["session"], sid)
            self.assertEqual((r["mode"], r["seat"], r["role"], r["events"], r["exit"]), ("read", None, None, 0, 0))
            self.assertEqual(r["level"], "info")

    def test_unlogged(self):
        for args in (["setup", "--help"], ["doctor", "--help"],
                     ["events", "export", "--invalid"]):
            with self.subTest(args=args), redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                try:
                    status = main(args)
                    if args[0] == "events":
                        self.assertEqual(status, 2)
                except SystemExit as exc:
                    self.assertEqual(exc.code, 0)
                self.assertNotIn("[aos:call:", err.getvalue())
                self.assertFalse(log.read(self.root, True))

    def test_visibility(self):
        runtime = self.layers["runtime"]
        runtime["log"]["level"] = "info"
        self.assertNotIn("call", self.cli("config"))
        self.assertIn("call", self.cli("seat", "start", "owner"))
        runtime["log"].update(level="debug", show_call=False)
        self.assertNotIn("call", self.cli("config"))
        runtime["log"]["show_call"] = True
        runtime["roles"]["owner"] = {"log": {"show_call": False}}
        self.assertNotIn("call", self.cli("seat", "list"))
        for args, visible in ((["seat", "list"], False), (["config"], True), (["bad"], True)):
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()) as err:
                main(args)
            row = log.read(self.root, True)[0]
            self.assertEqual(row["command"], "unknown" if args == ["bad"] else " ".join(args))
            if visible:
                self.assertEqual(err.getvalue().splitlines()[-1], f"[aos:call:{row['call']}]")
            else:
                self.assertNotIn("[aos:call:", err.getvalue())

    def test_join(self):
        import sqlite3
        from contextlib import closing

        call = self.cli("seat", "start", "owner")["call"]
        helper = log.Invocation(self.layers, time.monotonic(), "sync", "worker")
        helper.parent, helper.level = call, "trace"
        helper.step("sync.send", helper.ready)
        helper.flush()
        result = log.joined(self.root, True, call=call, effective="debug")
        self.assertEqual(result["helpers"][0]["call"], helper.call)
        self.assertEqual(result["helpers"][0]["steps"], 1)
        n = result["history"]["expected"]
        self.assertGreater(n, 0)
        self.assertIn(f"history {n}/{n} complete", log.joined(self.root, False, call=call, effective="debug"))
        for path in (self.root / "logs").glob("commands-*"):
            path.unlink()
        (self.root / "logs/gap").touch()
        missing = log.joined(self.root, True, call=call, effective="debug")["coverage"]
        self.assertEqual(missing["log"], "missing")
        self.assertIn("pruned", missing["reasons"])
        start = log.Invocation(self.layers, time.monotonic(), "inbox --wait", "wait")
        start.send([dict(kind="command.start", time=time.time(), elapsed_ms=0)])
        unfinished = log.joined(self.root, True, call=start.call, effective="debug")
        self.assertEqual(unfinished["coverage"]["log"], "unfinished")
        call = self.cli("inbox", "--wait", "--timeout", "0")["call"]
        with closing(sqlite3.connect(self.root / "events/events.sqlite")) as db, db:
            db.execute("UPDATE store SET floor=(SELECT min(seq) FROM events WHERE call=?)", (call,))
            db.execute("DELETE FROM events WHERE seq<=(SELECT floor FROM store)")
        partial = log.joined(self.root, True, call=call, effective="debug")["coverage"]
        self.assertEqual(partial["history"], "partial")
        self.assertIn("pruned", partial["reasons"])

    def test_text_cases(self):
        for level in ("off", "debug"):
            self.layers["runtime"]["log"]["level"] = level
            for path, (args, status) in CASES.items():
                with self.subTest(path=path, level=level):
                    with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                        self.assertEqual(main(args.split()), status)
                    self.assertNotIn("[aos:call:", out.getvalue())
                    if level == "debug":
                        row = log.read(self.root, True)[0]
                        self.assertEqual(err.getvalue().splitlines()[-1], f"[aos:call:{row['call']}]")
                    else:
                        self.assertNotIn("[aos:call:", err.getvalue())

    def test_malformed_call_row(self):
        call = "a" * 32
        folder = self.root / "logs"
        folder.mkdir(exist_ok=True)
        (folder / "commands-1.jsonl").write_text(json.dumps(
            dict(kind="command", call=call, time=1, elapsed_ms=2), separators=(",", ":")) + "\n")
        result = self.cli("events", "log", "--call", call)["result"]
        self.assertEqual(result["coverage"]["log"], "unknown")

    def test_numeric_step_status(self):
        trace = log.Invocation(self.layers, time.monotonic(), "config", "read")
        trace.level = "trace"
        trace.step("github.request", trace.ready, status=200)
        trace.finish([], 0, "OK")
        self.assertIn("github.request 200", log.joined(self.root, False, call=trace.call, effective="trace"))

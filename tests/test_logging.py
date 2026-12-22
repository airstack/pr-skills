import json
import os
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from aos.adapters.github import Github
from aos.adapters.harness import Harness
from aos.host import config, projects
from aos.host.cli import main
from aos.observe import log, reader
from aos.observe.store import Writer
from tests.test_coordination import CoordinationCase


class LoggingCase(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.root = self.host.store.root
        self.layers["runtime"]["log"]["level"] = "debug"
        self.resolve = projects.resolve
        self.enterContext(patch.object(projects, "resolve", return_value=self.layers))
        self.enterContext(patch.object(Harness, "identify", return_value=self.people["a"]))
        # Detached helpers can be collected during another in-process CLI call.
        # Reap them before their ResourceWarnings can contaminate captured JSON.
        from aos.host.cli import Host
        close_host = Host.close

        def settle_host(host):
            close_host(host)
            if host.duties:
                for child, _ in host.duties.active.values():
                    child.wait(timeout=10)
            if host.helper:
                host.helper.wait(timeout=10)

        self.enterContext(patch.object(Host, "close", settle_host))
        close = Writer.close

        def settle(writer):
            close(writer)
            if hasattr(writer, "worker"):
                writer.worker.wait(timeout=5)

        self.enterContext(patch.object(Writer, "close", settle))

    def cli(self, *args, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*args, "--json"])
        self.assertEqual(rc, status, err.getvalue())
        return json.loads(err.getvalue() if rc else out.getvalue())


class Logging(LoggingCase):
    def test_backfill_parent(self):
        from tests.test_broker import RUN, TREE

        self.layers["runtime"]["test_broker"]["backfill"] = True
        self.run_as("a", "seat", "start", "owner")
        with patch("aos.plugins.test_broker.head_tree", return_value=TREE), (
            patch("aos.plugins.test_broker.history", return_value=[RUN | dict(repo="")])
        ):
            result = self.cli("pr", "approve", "12")
        self.assertEqual(result["result"]["status"], "confirmed")
        rows = {r["command"]: r for r in log.read(self.root, True) if r["kind"] == "command"}
        child, primary = rows["pr tests publish"], rows["pr approve"]
        self.assertEqual(child["parent"], primary["call"])
        self.assertNotEqual(child["call"], primary["call"])
        self.assertEqual(child["seat"], primary["seat"])
        self.assertEqual(child["code"], "OK")
        self.assertGreater(child["events"], 0)

    def test_labels_only_for_written_commands(self):
        self.layers["runtime"]["telemetry"] = dict(enabled=True, tag="test")
        with patch("aos.integrations.telemetry.labels.labels", return_value={}) as labels:
            self.layers["runtime"]["log"]["level"] = "error"
            self.cli("config")
            labels.assert_not_called()
            self.layers["runtime"]["log"]["level"] = "debug"
            self.cli("config")
            labels.assert_called_once()

    def test_read_facts(self):
        from contextlib import chdir
        from aos.integrations.telemetry.export import read_fields

        project = self.config / "project.jsonc"
        project.write_text(json.dumps(config.load(project) | {
            "docs": {"pr": "rules"}, "docAliases": {"review": "pr:x.md#Review focus"}}))
        (self.cwd / "rules").mkdir()
        (self.cwd / "rules/x.md").write_text("# Review focus\nprivate body\n")
        self.layers["runtime"]["telemetry"] = dict(enabled=True, tag="test")
        self.layers["worktree"] = str(self.cwd)
        def counts():
            return [self.db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                    for table in ("seats", "threads", "presence")]
        before = counts()
        with chdir(self.cwd), patch.dict(os.environ, T3CODE_THREAD_ID="fixture"), patch(
                "aos.host.cli.Host", side_effect=AssertionError):
            self.cli("read", "@review", "rules/x.md#review-focus", "pr:x.md:/private.*/")
        self.assertEqual(counts(), before)
        row = log.read(self.root, True)[0]
        self.assertEqual(row["read"]["max_chars"], 25000)
        self.assertEqual(row["read"]["selectors"], 3)
        alias, plain, regex = row["reads"]
        self.assertEqual(alias["alias"], "review")
        self.assertEqual(alias["target"], plain["target"])
        self.assertEqual(plain["form"], "path")
        self.assertEqual(regex["target"], "pr:x.md")
        for value in (str(self.cwd), str(config.home()), "Review focus", "private body", "private.*"):
            self.assertNotIn(value, json.dumps(row))
        row["read"]["bad"] = alias["bad"] = "forbidden"
        self.assertNotIn("forbidden", json.dumps(read_fields(row)))
        self.assertNotIn("reads", read_fields(row | {"reads": [alias] * 65}))

    def test_role_reading_local_override(self):
        from contextlib import chdir

        self.enterContext(chdir(self.cwd))
        (self.cwd / "guide.md").write_text("one\ntwo\nthree")
        for layer, value in (("runtime", "missing.md"), ("runtime.local", "guide.md:2-5")):
            (self.config / (layer + ".jsonc")).write_text(json.dumps({"roles": {"owner": {"reads": [value]}}}))
        layers = config.checkout(self.cwd)
        self.layers["runtime"]["roles"] = layers["runtime"]["roles"]
        self.layers["sources"] = layers["sources"]
        output = self.cli("seat", "start", "owner")["result"]
        self.assertNotIn("missing.md", output)
        self.assertIn("aos read guide.md:2-5", output)
        expect = log.read(self.root, True)[0]["expect"]
        self.assertEqual(expect["source"], "runtime.local.jsonc")
        self.assertEqual(expect["targets"][0]["span"], [2, 3])

    def test_role_reading_windows(self):
        from contextlib import chdir
        from aos.integrations.telemetry.export import read_fields

        self.enterContext(chdir(self.cwd))
        project = self.config / "project.jsonc"
        data = config.load(project) | dict(docs={"docs": "manual", "pr": "rules"},
                                          docAliases={"development": "docs:a.md#New Topic"})
        project.write_text(json.dumps(data))
        (self.cwd / "manual").mkdir()
        (self.cwd / "manual/a.md").write_text("# New Topic\nprivate body\n# More\nend")
        skill = self.cwd / ".agents/skills/pr-owner"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "See `aos read --toc docs:a.md && aos read docs:b.md <path>`. "
            "Also `aos read docs:a.md --toc`.")
        (self.cwd / "manual/b.md").write_text("# B\n")
        roles = self.layers["runtime"]["roles"]
        roles["owner"] = {}
        start = ("seat", "start", "owner")
        first = self.cli(*start)["result"]
        roles["owner"]["reads"] = []
        with patch("aos.docs.reader.Document", side_effect=AssertionError):
            second = self.cli(*start)["result"]
        self.assertEqual(first.split("owner protocol")[1], second.split("owner protocol")[1])
        self.assertFalse(any("expect" in r for r in log.read(self.root, True)))
        roles["owner"]["reads"] = ["@development", "docs:a.md#new-topic", "manual/a.md#New Topic",
                                   "docs:b.md#B", "docs:b.md"]
        command = "aos read @development 'docs:a.md#new-topic' 'manual/a.md#New Topic'"
        for _ in range(2):
            output = self.cli(*start)["result"]
            self.assertIn(command, output.splitlines())
            self.assertNotIn("docs:b.md", output)
            self.assertNotIn("private body", output)
        rows = log.read(self.root, True)
        original = rows[0]["expect"]
        self.assertEqual(original, rows[1]["expect"])
        self.assertEqual(original["source"], "runtime.jsonc")
        for fact in original["targets"][:3]:
            self.assertEqual(fact["target"], "docs:a.md#new-topic")
            self.assertEqual(fact["span"], [1, 2])
        self.assertEqual([t["at"] for t in original["targets"]], ["start"]*3 + ["skill"]*2)
        self.assertIn(command, self.cli("seat", "protocol")["result"])
        preview_text = self.cli(*start, "--dry-run")["result"]["protocol"]
        self.assertEqual(preview_text.splitlines(), ["Repo reading for owner (runtime.jsonc roles.owner.reads):", command])
        self.assertFalse(any("expect" in r for r in log.read(self.root, True)[:2]))
        with redirect_stdout(StringIO()) as preview:
            self.assertEqual(main([*start, "--dry-run"]), 0)
        self.assertIn(command, preview.getvalue().splitlines())
        data["docAliases"]["development"] = "docs:a.md#More"
        project.write_text(json.dumps(data))
        self.assertIn(command, self.cli(*start)["result"])
        changed = log.read(self.root, True)[0]["expect"]
        self.assertNotEqual(original["digest"], changed["digest"])
        self.assertEqual(changed["targets"][0]["target"], "docs:a.md#more")
        roles["owner"]["reads"] = ["docs:b.md#B"]
        self.assertNotIn("Repo reading", self.cli(*start)["result"])
        self.assertNotEqual(changed["digest"], log.read(self.root, True)[0]["expect"]["digest"])
        with patch.object(Harness, "identify", return_value=self.people["b"]):
            self.cli(*start)
        self.assertNotEqual(rows[0]["seat"], log.read(self.root, True)[0]["seat"])
        roles["implementer"] = dict(reads=["docs:gone.md", "docs:a.md#Lost title", "/outside"])
        self.assertIn("aos read docs:gone.md", self.cli("seat", "start", "implementer", "--delegated")["result"])
        row = log.read(self.root, True)[0]
        self.assertEqual(rows[0]["seat"], row["seat"])
        expect = row["expect"]
        self.assertTrue(expect["delegated"])
        self.assertEqual(expect["role"], "implementer")
        self.assertEqual([f["error"] for f in expect["targets"]], ["not_found", "heading_not_found", "outside_root"])
        self.assertNotIn("target", expect["targets"][-1])
        for secret in ("private body", "Lost title", "/outside", str(self.cwd), str(config.home())):
            self.assertNotIn(secret, json.dumps(expect))
        self.assertEqual(read_fields(row), {"expect": expect})
        expect["extra"] = expect["targets"][0]["extra"] = "forbidden"
        self.assertNotIn("forbidden", json.dumps(read_fields(row)))
        expect["targets"] *= 6
        self.assertEqual(read_fields(row), {})

    def test_commands(self):
        self.cli("seat", "start", "owner")
        self.cli("seat", "list")
        self.cli("config")
        self.cli("ack", "m99999", status=2)
        rows = log.read(self.root, True)
        self.assertEqual([r["command"] for r in rows], ["ack", "config", "seat list", "seat start"])
        self.assertEqual(rows[0]["exit"], 2)
        first = rows[-1]
        self.assertEqual(first["role"], "owner")
        self.assertEqual(first["seat"], self.alias("a"))
        self.assertGreater(first["events"], 0)
        self.assertEqual(len(reader.page(self.root, call=first["call"])["events"]), first["events"])
        result = self.cli("events", "log", "--level", "info", "--call", first["call"], "--limit", "1")
        self.assertEqual(result["result"]["command"], first)
        self.assertEqual(result["result"]["coverage"]["history"], "complete")
        for args in (["--seat", first["seat"]], ["--since", "0"]):
            self.assertEqual(self.cli("events", "log", "--call", first["call"], *args, status=2)["code"], "USAGE")
        self.assertEqual(self.cli("events", "log", "--call", "bad", status=2)["code"], "USAGE")

    def test_redaction(self):
        token = "ghp_" + "x"*40
        with patch.dict(os.environ, GH_TOKEN=token):
            self.cli("pr", "review", "invalid", "--body", "private text " + token, status=2)
            self.cli("--" + token, status=2)
        rows = log.read(self.root, True)
        self.assertIn("--body", rows[-1]["flags"])
        for path in (self.root / "logs").glob("*.jsonl"):
            self.assertNotIn("private text", path.read_text())
            self.assertNotIn(token, path.read_text())

    def test_levels_and_failure(self):
        for value in ("verbose", None, 42):
            with self.assertRaises(ValueError):
                config.validate("runtime", {"log": {"level": value}})
        for level in config.LOG_LEVELS:
            self.layers["runtime"]["log"]["level"] = level
            self.cli("config")
            self.cli("bad", status=2)
        self.assertEqual(len(log.read(self.root, True, level="debug")), 2)
        self.assertEqual(len(log.read(self.root, True, level="error")), 5)
        with patch.object(Writer, "send", side_effect=OSError):
            self.cli("config")
            self.cli("bad", status=2)

    def test_trace(self):
        self.layers["runtime"]["log"]["level"] = "trace"
        provider = Github(self.root, client=lambda path: {})
        def printable(layers):
            provider.client("repos/private/name/issues/12?token=secret")
            return {}
        with patch.object(config, "printable", printable):
            self.cli("config")
        command, step = log.read(self.root, True)
        self.assertEqual(command["call"], step["call"])
        self.assertEqual(step["endpoint"], "repos/{owner}/{repo}/issues/{id}")
        self.assertEqual(step["status"], "ok")

    def test_wait_join(self):
        self.cli("seat", "start", "owner")
        self.layers["runtime"]["log"]["level"] = "off"
        self.layers["runtime"]["roles"]["owner"] = {"log": {"level": "trace"}}
        self.cli("inbox", "--wait", "--timeout", "0")
        rows = log.read(self.root, True)
        summary = next(r for r in rows if r["command"] == "inbox --wait" and r["kind"] == "command")
        call = summary["call"]
        self.assertEqual({r["kind"] for r in rows if r["call"] == call and r["kind"].startswith("wait.")},
                         {"wait.arm", "wait.timeout"})
        events = reader.page(self.root, call=call)["events"]
        self.assertEqual([e["type"] for e in events if e["type"].startswith("wait.")],
                         ["wait.started", "wait.ended"])

    def test_retention_and_loss(self):
        self.layers["machine"]["log_bytes"] = 1
        self.cli("config")
        self.assertFalse(log.read(self.root, True))
        self.assertTrue((self.root / "logs/gap").exists())
        (self.root / "logs").rename(self.root / "old")
        (self.root / "logs").write_text("blocked")
        self.cli("config")
        self.assertEqual(reader.status(self.host.store)["losses"]["log_write"], 1)

    def test_refusal_and_preview(self):
        from aos.core.store import Failure
        from aos.host.cli import Host

        self.cli("seat", "start", "owner", "--dry-run")
        self.assertEqual(log.read(self.root, True)[0]["mode"], "dry-run")
        with patch.object(Host, "dispatch", side_effect=Failure("FENCED")):
            for level in ("error", "warn"):
                self.layers["runtime"]["log"]["level"] = level
                self.cli("seat", "list", status=4)
        rows = log.read(self.root, True)
        self.assertEqual([r["level"] for r in rows], ["warn", "debug"])
        self.assertEqual(rows[0]["code"], "FENCED")

    def test_worker(self):
        import time
        from aos.integrations.t3.transport.t3_cli import T3CLI

        self.layers["runtime"]["log"]["level"] = "trace"
        trace = log.Invocation(self.layers, time.monotonic(), "inbox --wait", "wait")
        with patch.object(T3CLI, "_run", return_value=[]):
            log.worker(trace.context(), "duty.threads", T3CLI().thread_list, "private", 1)
        rows = log.read(self.root, True, call=trace.call)
        self.assertEqual([r["kind"] for r in rows], ["duty.threads", "t3"])
        self.assertEqual(rows[1]["tool"], "list")
        self.assertNotIn("private", json.dumps(rows))

    def test_info_and_role_levels(self):
        runtime = self.layers["runtime"]
        runtime["log"]["level"] = "info"
        self.cli("seat", "start", "owner")
        self.cli("seat", "list")
        self.cli("inbox", "--seat", self.alias("a"), "--dry-run")
        self.cli("bad", status=2)
        self.assertEqual([r["level"] for r in log.read(self.root, True)], ["error", "info"])
        runtime["log"]["level"] = "off"
        runtime["roles"]["owner"] = {"log": {"level": "trace"}}
        self.cli("seat", "list")
        self.cli("inbox", "--seat", self.alias("a"), "--dry-run")
        self.cli("config")
        rows = log.read(self.root, True)
        self.assertEqual(len(rows), 4)
        self.assertEqual([r["mode"] for r in rows[:2]], ["dry-run", "read"])
        runtime["log"]["level"] = "debug"
        runtime["roles"]["owner"]["log"]["level"] = "off"
        self.cli("seat", "list")
        self.assertEqual(log.read(self.root, True), rows)
        for value in ("debug", {"level": "bad"}, {"unknown": "info"}):
            with self.assertRaises(ValueError):
                config.validate("runtime", {"roles": {"owner": {"log": value}}})

    def test_pin_errors(self):
        from contextlib import chdir

        (self.config / "runtime.local.jsonc").write_text('{"log":{"level":"error"}}')
        with chdir(self.cwd), patch.object(config, "VERSION", "0.10.0"), patch.object(projects, "resolve", self.resolve):
            for pin, args in [({}, ["config"]), ({"aos": 123}, ["t3", "status"]),
                              ({"aos": "0.11.0"}, ["seat", "list"])]:
                (self.config / "project.jsonc").write_text(json.dumps({"id":"p7", "future": True} | pin))
                self.cli(*args, status=2)
        rows = log.read(self.root, True)
        self.assertEqual([r["command"] for r in rows], ["seat list", "t3", "config"])
        self.assertTrue(all(r["project"] == "p7" for r in rows))
        self.assertTrue(all(r["code"] == "CONFIG" for r in rows))

    def test_interrupt(self):
        from aos.host.cli import Host

        with redirect_stderr(StringIO()), patch.object(Host, "dispatch", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            main(["config"])
        row, = log.read(self.root, True)
        self.assertEqual((row["exit"], row["code"]), (130, "INTERRUPTED"))

    def test_wait_signals(self):
        import signal
        import subprocess
        import sys
        import time
        from pathlib import Path

        (self.config / "runtime.local.jsonc").write_text('{"log":{"level":"debug"}}')
        script = """
import os, signal, sys
from unittest.mock import patch
from aos.host.cli import main
with patch("aos.host.cli.listen", side_effect=lambda *args: os.kill(os.getpid(), int(sys.argv[1]))):
    sys.exit(main(["inbox", "--wait", "--timeout", "15"]))
"""
        for number, expected in ((signal.SIGTERM, 143), (signal.SIGKILL, -9)):
            result = subprocess.run(
                [sys.executable, "-P", "-c", script, str(int(number))],
                cwd=self.cwd, capture_output=True, timeout=10,
                env=dict(os.environ, PYTHONPATH=str(Path.cwd()), CODEX_THREAD_ID=f"wait-{number}"),
            )
            self.assertEqual(result.returncode, expected, result.stderr)
            end = time.monotonic() + 5
            while len(rows := log.read(self.root, True)) < (2 if expected == 143 else 3):
                self.assertLess(time.monotonic(), end, rows)
                time.sleep(.02)
        killed, terminated, started = rows
        self.assertEqual([r["kind"] for r in rows], ["command.start", "command", "command.start"])
        self.assertEqual(terminated["exit"], 143)
        self.assertEqual(terminated["call"], started["call"])
        self.assertNotEqual(killed["call"], started["call"])

    def test_log_loss_is_separate(self):
        from unittest.mock import Mock

        writer = Writer(self.root)
        writer.channel = Mock()
        writer.channel.send.side_effect = [OSError(), OSError(), None]
        writer.send({"rows": [{}, {}], "dropped": 1})
        self.assertEqual((writer.dropped, writer.log_dropped), (0, 3))
        writer.offer([{}])
        writer.offer([{}])
        self.assertEqual(json.loads(writer.channel.send.call_args.args[0])[:2], [1, 3])
        self.assertEqual((writer.dropped, writer.log_dropped), (0, 0))

    def test_helper_flushes_per_item(self):
        import time
        from unittest.mock import Mock
        from aos.host import sync

        self.layers["runtime"]["log"]["level"] = "trace"
        trace = log.Invocation(self.layers, time.monotonic(), "config", "read")
        store = Mock()
        store.write.return_value = True
        def item(*args):
            if store.history.send.called:
                packet = store.history.send.call_args.args[0]
                self.assertEqual(packet["rows"][0]["kind"], "helper.item")
        with (patch.object(sync, "_take", return_value=Mock()),
              patch.object(sync.sync, "next_item", side_effect=[{"due": 0}, {"due": 0}, None]),
              patch.object(sync, "work", side_effect=item)):
            log.worker(trace.context(), "helper", sync.drain, store, {}, self.host.policy)
        self.assertEqual(store.history.send.call_count, 2)
        summary, = log.read(self.root, True)
        self.assertNotEqual(summary["call"], trace.call)
        self.assertEqual(summary["parent"], trace.call)
        for call in store.history.send.call_args_list:
            self.assertEqual(call.args[0]["common"]["call"], summary["call"])

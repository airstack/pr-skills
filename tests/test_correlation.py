import base64
import io
import itertools
import json
import os
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from aos.adapters.harness import Harness
from aos.host.cli import main
from aos.integrations.telemetry import export
from aos.observe import log, store
from tests.test_logging import LoggingCase

FIXTURES = Path(__file__).parent / "fixtures/correlation"


class Correlation(LoggingCase):
    def setUp(self):
        super().setUp()
        # Keep lock-budget retries from shifting deterministic fixture IDs.
        self.enterContext(patch("aos.core.store.now", return_value=1.0))

    def test_attribution(self):
        self.layers["project"]["boards"]["main"]["repo"] = "acme/app"
        self.cli("seat", "start", "owner")
        self.cli("board", "assign", "pr:12", "--role", "owner")
        self.cli("report", "pr:12")
        read, write, _ = log.read(self.root, True)
        self.assertEqual(read["topics"], ["pr:acme/app#12"])
        self.assertEqual(write["topics"], read["topics"])
        self.assertEqual(read["events"], 0)
        from aos.core import topics
        from aos.core.store import Failure
        resolve = topics.resolve
        def refuse(*args):
            resolve(*args)
            raise Failure("USAGE")
        with patch.object(topics, "resolve", refuse):
            self.cli("report", "pr:12", status=2)
        self.assertEqual(log.read(self.root, True)[0]["topics"], read["topics"])
        self.assertFalse({"session", "tag", "harness", "agent", "worktree"} & read.keys())
        assigned = self.run_as("b", "board", "assign", "issue:2", "--role", "owner").split()[2]
        self.cli("seat", "start", "owner", "--assignment", assigned)
        self.cli("inbox")
        self.assertEqual(log.read(self.root, True)[0]["work"], ["issue:acme/app#2"])

    def test_labels(self):
        self.layers["runtime"]["telemetry"] = {"enabled": True, "tag": "fixture"}
        self.layers["worktree"] = str(self.cwd)
        identity = replace(self.people["a"], native="01234567-89ab-cdef-0123-456789abcdef")
        with patch.object(Harness, "identify", return_value=identity), patch.dict(
                os.environ, CODEX_THREAD_ID=identity.native, CLAUDE_CODE_SESSION_ID="",
                T3CODE_THREAD_ID="private-marker", CLAUDE_CODE_AGENT_ID="child"):
            self.cli("seat", "start", "owner")
            self.cli("inbox", "--wait", "--timeout", "0")
            rows = log.read(self.root, True)
            for row in rows:
                self.assertEqual(row["session_from"], "seat")
                self.assertEqual(row["harness"], "codex")
                self.assertEqual(row["agent"], "child")
                self.assertEqual(row["worktree"], "primary")
            self.cli("config")
            self.assertEqual(log.read(self.root, True)[0]["session_from"], "env")
            os.environ["CODEX_THREAD_ID"] = "invalid"
            self.cli("seat", "list")
            self.assertNotIn("harness", log.read(self.root, True)[0])
            self.cli("ack", "private-value", status=2)
        for value in ("private-marker", "private-value", str(self.cwd), str(self.root)):
            self.assertNotIn(value, json.dumps(log.read(self.root, True)))

    def test_fixture(self):
        self.layers["runtime"]["telemetry"] = {"enabled": True, "tag": "fixture"}
        from aos.docs.roots import Roots
        from aos.docs.reader import Document

        def portable_document(path):
            document = Document(path)
            document.path = "/fixture/guides/fixture.md"
            return document

        self.enterContext(patch("aos.docs.reader.Document", portable_document))
        self.layers["project"]["docs"] = {"pr": "guides"}
        (self.cwd / "guides").mkdir()
        (self.cwd / "guides/fixture.md").write_text("# Fixture\nRead this line.\n")
        self.enterContext(patch.object(Roots, "current", return_value=Roots(self.cwd, {"pr": "guides"})))
        linked = self.cwd / "linked"
        linked.mkdir()
        (linked / ".git").write_text("gitdir: ../.git/worktrees/feature\n")
        self.layers["worktree"] = str(linked)

        now = 1797847460
        outputs = []
        def persist(writer, batch):
            if isinstance(batch, dict):
                for row in batch["rows"]:
                    row.update(time=now, elapsed_ms=1.0)
                    if "phases_ms" in row:
                        row["phases_ms"] = dict(startup=0, lock=0, handler=1, commit=0, output=0)
                log.append(writer.root, batch)
            else:
                for event in batch:
                    event["recorded_at"] = now
                    if event["type"] == "wait.ended":
                        event["data"]["elapsed"] = 0
                store.record(writer.root, batch)
        self.enterContext(patch("aos.plugins.coordination.protocol_parts", return_value=("Fixture protocol", None)))
        self.enterContext(patch.object(store.Writer, "send", persist))
        self.enterContext(patch("time.time", side_effect=lambda: now))
        # On a loaded machine a retried write takes one more ID, and all later IDs differ from the fixture.
        self.enterContext(patch.multiple("aos.core.store", WORK_SECONDS=60, HOLD_SECONDS=60))
        from importlib import import_module
        for name in ("actions", "claims", "waits", "mail", "content", "seats", "views", "router"):
            import_module("aos.core." + name)
        for index, module in enumerate(("aos.observe.log", "aos.observe.store", "aos.core.seats", "aos.core.store", "aos.host.cli", "aos.core.mail", "aos.core.waits", "aos.core.content", "aos.host.reach")):
            self.enterContext(patch(module + ".uid", side_effect=lambda ids=itertools.count(index * 1000 + 1): f"{next(ids):032x}"))
        self.enterContext(patch("aos.core.actions.uid", side_effect=lambda ids=itertools.count(9001): f"{next(ids):032x}"))
        self.enterContext(patch("aos.core.sync.uid", side_effect=lambda ids=itertools.count(10001): f"{next(ids):032x}"))
        from aos.host import reach
        from aos.host.duties import Duties
        from aos.integrations.t3.threads import Threads

        self.enterContext(patch.object(Duties, "launch"))
        source = Mock()
        adapter = source.for_provider.return_value
        adapter.hint.return_value = "fixture"
        requests = {}
        def observe(model, thread="fixture-parent"):
            requests[thread] = model
            adapter.observe.side_effect = lambda key, timeout: Threads.evidence(dict(
                status="running", settled=False, archived=False, pendingRequestCount=0,
                model=requests[key], providerInstanceId="fixture"))
            reach.refresh(self.host.store, source, 0, force=True)

        def capture(args, structured=True):
            nonlocal now
            now += 1
            words = args.split() + (["--json"] if structured else [])
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                status = main(words)
            self.assertEqual(status, 2 if "invalid" in args else 0)
            outputs.append(dict(command=args, structured=structured,
                                stdout=base64.b64encode(out.getvalue().encode()).decode(),
                                stderr=base64.b64encode(err.getvalue().encode()).decode()))

        for person, key, digit in (("a", "CLAUDE_CODE_SESSION_ID", "1"), ("b", "CODEX_THREAD_ID", "2")):
            native = f"{digit*8}-{digit*4}-4000-8000-{digit*12}"
            identity = replace(self.people[person], native=native)
            roles = self.layers["runtime"]["roles"]
            roles["owner"] = dict(model="m-x", effort="medium")
            if person == "a":
                identity = replace(identity, thread_provider="t3", thread="fixture-parent")
                roles["owner"] = dict(model="m-b", effort="high", models=["m-b", "m-a"])
            self.people[person] = identity
            with patch.object(Harness, "identify", return_value=identity), patch.dict(os.environ, {
                    "CODEX_THREAD_ID": "", "CLAUDE_CODE_SESSION_ID": "", "CLAUDE_CODE_AGENT_ID": "", key: native}):
                for args in ("seat start owner", "inbox", "pr ready 12", "read pr:fixture.md",
                             "ack --invalid", "inbox --wait --timeout 0", "t3 --invalid"):
                    for structured in (False, True):
                        if person == "b" and args.startswith("inbox --wait"):
                            args = "inbox --wait --timeout 1"
                            self.run_as("a", "inbox", "send", self.alias("b"), "wake")
                        if person == "a" and args == "inbox":
                            observe("m-c" if structured else "m-b")
                        capture(args, structured)
                if person == "a":
                    roles["owner"]["model"] = "m-c"
                    capture("seat start owner")  # Same execution keeps m-b and records latest m-c.
                    os.environ["CLAUDE_CODE_AGENT_ID"] = "child"
                    roles["implementer"] = dict(model="m-a")
                    with patch.object(Harness, "identify", return_value=replace(identity, child=True, agent="child")):
                        capture("seat start implementer --delegated", False)
                        capture("inbox")

        # Exercise each concrete request using the same background path as the parent.
        cases = (
            ("alternative", {"models": ["m-b", "m-a"]}, "m-a"),
            ("outside", {"models": ["m-b", "m-a"]}, "m-c"),
            ("list-only", {"models": ["m-b", "m-a"]}, None),
            ("effort-only", {"effort": "high"}, None),
            ("changed", {"model": "m-c"}, None),
        )
        for index, (name, settings, model) in enumerate(cases, 3):
            native = f"00000000-0000-4000-8000-{index:012d}"
            roles["owner"] = settings
            identity = replace(self.people["c"], native=native, child=bool(model),
                               thread=name if model else "", thread_provider="t3" if model else "")
            with patch.object(Harness, "identify", return_value=identity), patch.dict(os.environ, {
                    "CODEX_THREAD_ID": native, "CLAUDE_CODE_SESSION_ID": "", "CLAUDE_CODE_AGENT_ID": ""}):
                start = "seat start owner" + (" --return-to @owner-1" if model else "")
                capture(start)
                if model:
                    observe(model, name)
                    capture(start)
                if name == "outside":
                    self.db.execute("UPDATE seats SET auto_memberships='[]',retired=1 WHERE execution=(SELECT max(id) FROM executions)")
                    capture("inbox")
                    observe(model, name)
                    capture("inbox")

        with redirect_stdout(io.StringIO()) as out, patch("sys.stdin", io.StringIO("{}")):
            export.run(self.layers, "aos/0.10", False)
        pages = [json.loads(line) for line in out.getvalue().splitlines()]
        for page in pages[1:]:
            self.assertNotIn(str(self.cwd), json.dumps(page))
            self.assertNotIn(str(self.root), json.dumps(page))
        for output in outputs:
            for field in ("stdout", "stderr"):
                self.assertNotIn(str(self.cwd).encode(), base64.b64decode(output[field]))
        pages[0]["primary"] = "/fixture"
        pages[0]["source"] = "p7:" + "0" * 32
        checkpoint = pages[-1]["checkpoint"]
        checkpoint.update(source=pages[0]["source"], observed_us=now * 1000000)
        checkpoint["logs"] = {key.split(":")[0] + ":1:1": value for key, value in checkpoint["logs"].items()}
        for name, records in (("export", pages), ("outputs", outputs)):
            data = "".join(json.dumps(row, sort_keys=True) + "\n" for row in records)
            target = FIXTURES / (name + ".jsonl")
            self.assertEqual(data, target.read_text())

    def test_docs_header(self):
        self.layers["project"]["docs"] = {"guide": "docs/guides", "bad": "/private", "escape": "../private"}
        with redirect_stdout(io.StringIO()) as out:
            export.run(self.layers, "aos/0.10", True)
        self.assertEqual(json.loads(out.getvalue())["docs"], {"guide": "docs/guides"})

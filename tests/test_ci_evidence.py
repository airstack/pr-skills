"""Synthetic broker history through both publishers and the recorded GitHub feed."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import chdir, closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aos.adapters import test_evidence
from aos.adapters.fake import EvidenceLedger
from aos.adapters.github import APIError, Github, iso
from aos.core import Failure, claims, topics
from aos.host import poll, projects
from aos.host.cli import Host
from aos.sdk import Instance
from tests.test_host import repo
from tests.test_providers import Replay

REPO = "sample/project"
PUBLISH = ("pr", "tests", "publish")
CREATE = ("pr", "create", "--branch", "b", "--title", "work")
ROOT = Path(__file__).resolve().parents[1]


class Remote(Replay):
    lose = False

    def __init__(self, path):
        super().__init__(path)
        self.save([])
        self.data["comments"][0]["html_url"] = "https://example.invalid/comments/1"
        self.data.update(reviews=[], checks=dict(check_runs=[], total_count=0))
        self.statuses = {}
        self.writes = []

    def __call__(self, url, method="GET", data=None, **kwargs):
        if url.endswith("/commits/b"):
            return self.data["pr"]["head"]
        if "/statuses?" in url:
            return self.statuses.get(url.split("/commits/")[1].split("/")[0], [])
        if method != "GET":
            self.writes.append(url)
            if url.endswith("/pulls"):
                return self.data["pr"]
            if url.endswith("/reviews"):
                return dict(id=300, state="APPROVED")
            if "/statuses/" in url:
                row = dict(data, id=len(self.writes), creator=dict(login="sample"),
                           updated_at=iso(time.time()-10))
                self.statuses.setdefault(url.split("/")[-1], []).insert(0, row)
                return row
        row = super().__call__(url, method, data, **kwargs)
        if self.lose and method == "POST":
            raise APIError()
        return row


class Evidence:
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = self.tmp / "repo"
        config = repo(root)
        project = dict(id="p7", account="sample", review=dict(required=1),
                       boards=dict(main=dict(repo=REPO, repo_id=101)), adapters=dict(forge="github"))
        (config / "project.jsonc").write_text(json.dumps(project))
        enabled = not self._testMethodName.startswith(("test_f8_", "test_f9_"))
        (config / "runtime.local.jsonc").write_text(
            '{"test_broker":{"backfill":true}}' if enabled else "{}")
        self.enterContext(chdir(root))
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.tmp / "home")))
        self.a, self.b = self.commit("A"), self.commit("B")
        self.unit = dict(self.a, repo=REPO, suite="unit", id="L1", endedHow="done",
                         shape="whole", exitCode=0, where="remote",
                         startedAt="2026-01-01T00:00:00Z", endedAt="2026-01-01T00:01:00Z")
        self.lint = dict(self.unit, suite="lint", id="L2", exitCode=1)
        self.connect(root)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "git").symlink_to(shutil.which("git"))
        self.broker = self.bin / "test-broker"
        self.log = self.bin / "calls"
        self.log.touch()
        self.broker.write_text('''#!/bin/sh
cd "${0%/*}"
echo "$@" >> calls
[ "$1" = usage ] || exit 9
[ ! -f fail ] || exit 1
[ ! -f slow ] || exec /bin/sleep 60
exec /bin/cat history
''')
        self.broker.chmod(0o700)
        self.enterContext(patch.dict(os.environ, PATH=str(self.bin)))
        self.addCleanup(self.check_calls)
        self.history(self.unit)

    def connect(self, root):
        projects.register(root, "dev", "test")
        layers = projects.resolve(root)
        layers["project"]["adapters"]["forge"] = self.forge
        self.host = Host(projects.Resolved(layers))
        self.addCleanup(self.close_host, self.host)
        self.db = self.host.store.db
        self.remote = Remote(self.tmp / "comments")
        self.move(self.a)
        self.adapter = self.host.providers[self.forge]
        self.source = topics.source(self.host.layers, "pr:sample/project#12")
        if self.forge == "github":
            self.adapter.client = self.remote
            self.reader = self.adapter
        else:
            # The fake ledger has a fixed SHA and no feed. Supply the fixture
            # head and replay its durable rows through the same poll parser.
            self.reader = Github(self.tmp, provider=self.forge, client=self.remote)
            candidate = self.adapter.candidate
            self.adapter.candidate = lambda *a, **kw: dict(candidate(*a, **kw), head=self.head)
            self.enterContext(patch.object(EvidenceLedger, "head", lambda ledger: self.head))
        self.enterContext(patch("aos.host.sync.ensure"))
        self.enterContext(patch("aos.core.actions.claims.gone", return_value=True))
        sender = SimpleNamespace(identity=claims.identity(), close=lambda: None,
                                 push=lambda attempt, payload: self.adapter.execute(attempt, 5))
        self.enterContext(patch("aos.host.actions.Sender", return_value=sender))
        self.people = [Instance("dev", claims.identity(), str(i)) for i in range(2)]
        self.call("pr", "claim", "12")

    def close_host(self, host):
        host.close()
        if hasattr(host.writer, "worker"):
            host.writer.worker.wait(timeout=5)

    def commit(self, value):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                            "user.email=test@example.invalid", *args], text=True).strip()
        Path("file").write_text(value)
        git("add", "file")
        head = git("commit-tree", git("write-tree"), "-m", value, *(["-p", "HEAD"] if value == "B" else []))
        git("update-ref", "HEAD", head)
        return dict(head=git("rev-parse", "HEAD"), tree=git("rev-parse", "HEAD^{tree}"))

    def check_calls(self):
        for line in self.log.read_text().splitlines():
            self.assertEqual(line, "usage --runs --json --no-color --days 7 --repo sample/project")

    def move(self, commit):
        self.head = commit["head"]
        self.remote.data["pr"]["head"]["sha"] = self.head

    def history(self, *rows):
        (self.bin / "history").write_text(json.dumps(dict(schema="test-broker-usage/2", runs=rows)))

    def call(self, *args, actor=0, **kw):
        return self.host.dispatch(args, instance=self.people[actor], **kw)[0]

    def publish(self, **kw):
        return self.call(*PUBLISH, "12", "--verified", "--head", self.head, **kw)

    def refresh(self):
        if self.forge != "github" and self.adapter.path.exists():
            with closing(sqlite3.connect(self.adapter.path)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='publications'").fetchone():
                    rows = db.execute("SELECT rowid,topic,kind,data FROM publications ORDER BY rowid DESC")
                    comments, statuses = [], {}
                    for key, topic, kind, raw in rows:
                        row = dict(json.loads(raw), id=key, updated_at=iso(time.time()-10))
                        if kind == "comment":
                            comments.append(dict(self.remote.data["comments"][0], **row))
                        else:
                            statuses.setdefault(topic.removeprefix(REPO + "/"), []).append(row)
                    self.remote.save(comments)
                    self.remote.statuses = statuses
        self.db.execute("UPDATE feeds SET cursor=NULL")
        for _ in range(10):
            if poll.refresh(self.host.store, self.source.key, self.reader, interval=0).coverage != "scanning":
                break
        else:
            self.fail("unbounded poll")
        return self.call("pr", "tests", "12"), self.call("report", "pr:12")

    def records(self):
        comment, = self.remote.rows()
        return test_evidence.parse(comment["body"], REPO, 12)

    def test_f1_results(self):
        self.history(self.unit, self.lint)
        output = self.publish()
        docs = (ROOT / "docs/test-broker.md").read_text()
        published, reported = [part.split("```")[0].strip() for part in docs.split("```text")[1:]]
        self.assertIn(published, output)
        for text in self.refresh():
            for line in reported.splitlines():
                self.assertIn(line, text.splitlines())
            self.assertIn("Checks · 1/2 passing", text)
            self.assertIn("status · test-broker/unit · success · verified · run L1 · remote", text)
            self.assertIn("status · test-broker/lint · failure · verified · run L2 · remote", text)
        self.assertEqual(len(self.records()), 2)
        self.assertEqual(len(self.remote.statuses.get(self.head, [])), 2)
        marker = docs.split("```html")[1].split("```")[0].strip()
        example, = test_evidence.parse(marker, REPO, 12)
        actual, = [r for r in self.records() if r["suite"] == "unit"]
        self.assertEqual(dict(example, **self.a), actual)

    def failure(self, code, operation, *args):
        with self.assertRaises(Failure) as caught:
            operation(*args)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.details

    def assert_no_write(self):
        self.assertEqual(self.remote.writes, [])
        if self.forge != "github" and self.adapter.path.exists():
            with closing(sqlite3.connect(self.adapter.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM publications").fetchone()[0], 0)

    def test_f2_create(self):
        row, notes = self.host.dispatch(CREATE, instance=self.people[0])
        self.assertEqual(row["status"], "confirmed")
        self.assertEqual(row["head"], self.head)
        self.assertIn("Test evidence · confirmed", str(notes))
        for text in self.refresh():
            self.assertIn("unit · success · verified", text)
        self.assertEqual(self.records()[0]["head"], self.head)

    def test_f3_move(self):
        self.history(self.unit, self.lint)
        self.publish()
        self.refresh()
        before = self.records()
        self.move(self.b)
        details = self.failure("UNAVAILABLE", self.publish)
        self.assertEqual(details["other_heads"], 2)
        for text in self.refresh():
            self.assertNotIn("status · test-broker/", text)
        self.assertEqual(self.records(), before)
        self.assertEqual(len(self.remote.statuses[self.a["head"]]), 2)
        self.assertNotIn(self.head, self.remote.statuses)
        self.history(dict(self.unit, **self.b, id="L3"))
        self.publish()
        tests, report = self.refresh()
        self.assertIn("History · unit · " + self.a["head"], tests)
        self.assertIn("verified · run L3", report)
        self.assertCountEqual([r["run"] for r in self.records()], ["L1", "L2", "L3"])

    def test_f4_races(self):
        original = self.adapter.candidate

        def change(*args, **kw):
            result = original(*args, **kw)
            self.move(self.b)
            return result

        with patch.object(self.adapter, "candidate", change):
            self.assertEqual(self.failure("CONFLICT", self.publish)["moved"], self.b["head"])
        self.move(self.a)
        execute = self.adapter.execute

        def advance(*args):
            self.move(self.b)
            return execute(*args)

        with patch.object(self.adapter, "execute", advance):
            self.assertIn("head moved", self.failure("REJECTED", self.publish)["proof"])
        self.assert_no_write()

    def test_f5_reruns(self):
        runs = [dict(self.unit, id=f"L{i}", exitCode=code, startedAt=f"2026-01-01T00:00:0{i}Z")
                for i, code in enumerate([1, 0, 0, 1, 0, 1], 1)]
        for n, state in [(5, "success"), (6, "failure")]:
            self.history(*runs[:n])
            self.publish()
            tests, report = self.refresh()
            ids = [f"L{i}" for i in range(n, n-3, -1)]
            self.assertEqual([r["run"] for r in self.records()], ids)
            self.assertIn(f"unit · {state} · verified · run L{n}", report)
            history = [line.split("run ")[1].split()[0] for line in tests.splitlines()
                       if line.startswith("History · unit")]
            self.assertEqual(history, ids)

    def test_f6_skipped(self):
        cases = [
            (dict(tree=self.b["tree"]), "tree differs from the head (dirty or other snapshot)"),
            (dict(tree=None), "no tree recorded"), (dict(shape="part"), "narrowed run"),
            (dict(argsN=2), "narrowed run"), (dict(exitCode=3), "exit 3 is not a test result"),
            (dict(exitCode=137), "exit 137 is not a test result"),
            (dict(endedHow="infra"), "infrastructure failure"),
            *((dict(endedHow=v), v) for v in ("not started", "released", "advised")),
            (dict(endedHow=None), "did not complete (running)"),
        ]
        self.history(*(dict(self.unit, id=str(i), **change) for i, (change, _) in enumerate(cases)))
        skipped = self.failure("UNAVAILABLE", self.publish)["skipped"]
        self.assertEqual([(row["run"], row["reason"]) for row in skipped],
                         [(str(i), reason) for i, (_, reason) in enumerate(cases)])
        self.assert_no_write()

    def test_narrow_runs_get_a_named_reason_and_a_fallback(self):
        fallback = f"aos pr tests publish 12 --state success --head {self.head}"
        self.history()
        details = self.failure("UNAVAILABLE", self.publish)
        self.assertIn("only whole-suite runs count", details["message"])
        self.assertNotIn("narrow runs", details["message"])
        self.assertTrue(details["next"].endswith(fallback), details["next"])
        self.history(*(dict(self.unit, id=f"N{i}", argsN=2) for i in range(7)),
                     dict(self.unit, **self.b, id="OTHER", argsN=2), dict(self.unit, id="DIRTY", tree=None))
        details = self.failure("UNAVAILABLE", self.publish)
        self.assertTrue(details["message"].endswith(
            "narrow runs for this head: " + ", ".join(f"unit run N{i}" for i in range(5)) + " and 2 more"),
            details["message"])
        self.assertTrue(details["next"].endswith(fallback))
        self.assert_no_write()
        # The printed command works as written.
        row, _ = self.host.dispatch(tuple(fallback.split()[1:]), instance=self.people[0])
        self.assertEqual(row["status"], "confirmed")

    def test_f7_unavailable(self):
        # Shorten only the synthetic broker timeout. Each approval needs
        # a fresh head so the host does not reuse a confirmed review.
        run = subprocess.run

        def bounded(args, **kw):
            if args[0] == "test-broker" and (self.bin / "slow").exists():
                kw["timeout"] = 0.1
            return run(args, **kw)

        for name, reason in [("missing", "PATH"), ("fail", "failed (1)"), ("slow", "timeout"),
                             ("invalid", "invalid JSON"), ("schema", "test-broker-usage/3")]:
            with self.subTest(name=name), patch.object(subprocess, "run", bounded):
                self.move(self.commit(name))
                marker = self.bin / name
                if name == "missing":
                    self.broker.rename(marker)
                else:
                    marker.touch()
                (self.bin / "history").write_text("!" if name == "invalid" else '{"schema":"test-broker-usage/3"}')
                details = self.failure("UNAVAILABLE", self.publish)
                self.assertIn(reason, details["message"])
                self.assertEqual(details["next"], "test-broker doctor")
                row, notes = self.host.dispatch(("pr", "approve", "12"), instance=self.people[0])
                self.assertEqual(row["status"], "confirmed")
                note, = notes
                self.assertIn(reason, note)
                self.assertIn("retry: aos pr tests publish 12 --verified --head " + self.head, note)
                if name == "missing":
                    marker.rename(self.broker)
                else:
                    marker.unlink()

    def workflow(self):
        receipts = []
        for cmd in (("pr", "ready", "12"), ("pr", "approve", "12"), CREATE):
            row, notes = self.host.dispatch(cmd, instance=self.people[0])
            self.assertEqual(row["status"], "confirmed")
            # Attempt IDs and review URLs are unique to each invocation.
            receipts.append(({k: v for k, v in row.items() if k not in ("attempt", "url")}, notes))
        self.assertEqual(self.log.read_text(), "")
        return receipts

    def test_f8_disabled(self):
        self.workflow()
        self.publish()
        self.call(*PUBLISH, "12", "--state", "success")
        for text in self.refresh():
            self.assertIn("aos/manual · success · manual", text)
            self.assertIn("unit · success · verified", text)

    def test_f9_offline(self):
        baseline = self.workflow()
        self.broker.unlink()
        with patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.tmp / "offline")):
            self.connect(Path.cwd())
            self.assertEqual(self.workflow(), baseline)
            self.refresh()

    def test_f10_partial(self):
        if self.forge == "github":
            self.remote.lose = True
        else:
            save = self.enterContext(patch.object(EvidenceLedger, "save", autospec=True,
                                                  side_effect=EvidenceLedger.save))
            self.adapter.control.write_text("lost")
        attempt = self.failure("UNCERTAIN", self.publish)["attempt"]
        if self.forge == "github":
            self.remote.lose = False
        else:
            self.adapter.control.unlink()
        row, notes = self.host.dispatch(("pr", "approve", "12"), instance=self.people[0])
        self.assertEqual(row["status"], "confirmed")
        self.assertIn("--inspect " + attempt, str(notes))
        details = self.failure("UNAVAILABLE", self.call, *PUBLISH, "--inspect", attempt)
        self.assertIn("absent · partial", details["message"])
        self.refresh()
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.remote.statuses.get(self.head, []), [])
        self.assertIn("confirmed", self.publish())
        self.assertIn("unchanged", self.publish())
        for text in self.refresh():
            self.assertIn("unit · success · verified", text)
        self.assertEqual(len(self.remote.statuses.get(self.head, [])), 1)
        if self.forge == "github":
            self.assertEqual(sum("comments" in url for url in self.remote.writes), 1)
        else:
            save.assert_called_once()

    def test_f11_unconfirmed(self):
        self.remote.statuses[self.head] = [dict(id=42, context="test-broker/unit", state="success",
                                            creator=dict(login="sample"), updated_at=iso(time.time()-10))]
        for text in self.refresh():
            self.assertIn("unit · success · unconfirmed", text)
        self.failure("USAGE", self.call, *PUBLISH, "12", "--state", "success", "--context", "test-broker/unit")

    def test_f12_machines(self):
        self.call("seat", "start", "owner")
        self.publish()
        self.history(dict(self.unit, suite="e2e", id="L2"))
        with patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.tmp / "second")):
            projects.register(Path.cwd(), "second", "test")
            layers = projects.resolve(Path.cwd())
            layers["project"]["adapters"]["forge"] = self.forge
            other = Host(projects.Resolved(layers))
            self.addCleanup(self.close_host, other)
            with patch.dict(other.providers.data, {self.forge: self.adapter}):
                actor = Instance("second", claims.identity(), "second")
                other.dispatch(("seat", "start", "reviewer"), instance=actor)
                other.dispatch((*PUBLISH, "12", "--verified"), instance=actor)
        for text in self.refresh():
            self.assertIn("unit · success · verified", text)
            self.assertIn("e2e · success · verified", text)
        rows = self.records()
        self.assertEqual({r["suite"]: r["role"] for r in rows}, {"unit": "owner", "e2e": "reviewer"})
        self.assertEqual(len({r["seat"] for r in rows}), 2)

    def test_f13_malformed(self):
        self.publish()
        body = test_evidence.header(REPO, 12)
        if self.forge == "github":
            self.remote.save([dict(self.remote.rows()[0], body=body)])
        else:
            with closing(sqlite3.connect(self.adapter.path)) as db:
                db.execute("UPDATE publications SET data=json_set(data,'$.body',?) WHERE kind='comment'", (body,))
                db.commit()
        writes = len(self.remote.writes)
        self.assertIn("cannot safely edit", self.failure("REJECTED", self.publish)["proof"])
        self.assertEqual(len(self.remote.writes), writes)
        for text in self.refresh():
            self.assertIn("unit · success · unconfirmed", text)
        self.assertEqual(self.remote.rows()[0]["body"], body)
        fact, = self.db.execute("SELECT details FROM facts WHERE kind='evidence'")
        self.assertTrue(json.loads(fact[0])["malformed"])

    def test_f14_no_mail(self):
        self.publish()
        self.refresh()
        self.assertEqual(self.db.execute("SELECT count(*) FROM facts WHERE kind='evidence' AND subject IS NULL").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM mail WHERE visibility='import'").fetchone()[0], 0)


class GitHub(Evidence, unittest.TestCase):
    forge = "github"


class Fake(Evidence, unittest.TestCase):
    forge = "fake-github"


class ImportBudget(unittest.TestCase):
    def test_f9_imports(self):
        for forge in ("Fake", "GitHub"):
            case = f"tests.test_ci_evidence.{forge}.test_f9_offline"
            run = subprocess.run([sys.executable, "-X", "importtime", "-m", "unittest", case],
                                 cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr[-1500:])
            modules = [line.split("|")[-1].strip() for line in run.stderr.splitlines() if line.startswith("import time:")]
            self.assertIn("aos.plugins.broker_report", modules)
            self.assertNotIn("aos.plugins.test_broker", modules)

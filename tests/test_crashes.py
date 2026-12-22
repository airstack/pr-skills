from aos.plugins.inbox import Policy

"""Stop at real publication, transaction, transport, evidence and output boundaries."""

from contextlib import closing
import os
import subprocess
import sys
import signal
import sqlite3
import time
from unittest.mock import patch

from aos.adapters.fake import Fake
from aos.core import claims, content, sync
from aos.core.store import Store, Failure
from aos.host import sync as delivery
from aos.observe import reader, store as history
from aos.sdk import Destination
from tests.base import Case, retry_fixture_writes, settle

DEST = Destination("fake-github", "account", "pr:1", "pr.comment")
POLICY = sync.Policy(lease=5, backoff=0.01, request=1.5, retries=8)


def halt():
    os.kill(os.getpid(), signal.SIGSTOP)


def wrap(fn, after):
    def stop(*args, **kwargs):
        if not after:
            halt()
        value = fn(*args, **kwargs)
        if after:
            halt()
        return value

    return stop


class PausedFake(Fake):
    def push(self, *args):
        if not self.after:
            os.killpg(os.getpgrp(), signal.SIGSTOP)
        result = super().push(*args)
        if self.after:
            os.killpg(os.getpgrp(), signal.SIGSTOP)
        return result


def launch(root, boundary, after):
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from tests.test_crashes import send_child; import sys,pathlib; send_child(pathlib.Path(sys.argv[1]),sys.argv[2],sys.argv[3]=='True')",
            str(root),
            boundary,
            str(after),
        ]
    )


def send_child(root, boundary, after):
    os.setsid()
    store = Store(root, "p7")
    store.routing = Policy()
    retry_fixture_writes(store)
    fake = Fake(root)

    class Direct:
        def offer(self, events):
            history.record(root, events)

    store.history = Direct()
    if boundary == "publish":
        os.link = wrap(os.link, after)
    if after and boundary in ("commit", "evidence"):
        operation = None
        request = sync.request

        def capture(*args, **kwargs):
            nonlocal operation
            first = operation is None
            operation, intent = request(*args, **kwargs)
            # Exercise a rollback before this child's first successful write.
            if first:
                raise Failure("BUDGET")
            return operation, intent

        def timing(first, acquired, prepared, ended, retries, outcome):
            if outcome != "committed" or operation is None:
                return
            query = (
                "SELECT 1 FROM outbox WHERE id=?"
                if boundary == "commit"
                else "SELECT 1 FROM evidence WHERE operation=?"
            )
            if store.db.execute(query, (operation,)).fetchone():
                halt()

        sync.request = capture
        store.timing = timing
    if boundary == "commit" and not after:
        original = store.write

        def write(handler, **options):
            return original(wrap(handler, True), **options)

        store.write = write
    if boundary == "start":
        sync.start = wrap(sync.start, after)
    if boundary == "history":
        store.history.offer = wrap(store.history.offer, after)
    if boundary == "remote":
        fake = PausedFake(root)
        fake.after = after
    if boundary == "evidence" and not after:
        sync.record = wrap(sync.record, True)
    result = delivery.send(
        store,
        {"fake-github": fake},
        DEST,
        body=b"secret body",
        policy=POLICY,
        launch=False,
    )
    if boundary == "output":
        wrap((root / "output").write_text, after)(str(result))


class Crashes(Case):
    def test_kill_matrix(self):
        retry_fixture_writes(self.store)
        for boundary in (
            "publish",
            "start",
            "commit",
            "history",
            "remote",
            "evidence",
            "output",
        ):
            for after in (False, True):
                with self.subTest(boundary=boundary, after=after):
                    self.check_boundary(boundary, after)

    def check_boundary(self, boundary, after):
        db = self.db
        before = db.execute("SELECT count(*) FROM messages").fetchone()[0]
        process = launch(self.root, boundary, after)
        pid = process.pid
        stopped = os.waitpid(pid, os.WUNTRACED)[1]
        self.assertTrue(os.WIFSTOPPED(stopped))
        os.killpg(pid, signal.SIGKILL)
        process.wait(timeout=4)
        committed = boundary not in ("publish", "start", "commit") or (
            boundary == "commit" and after
        )
        expected = before + int(committed)
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        for table, multiple in [
            ("messages", 1),
            ("obligations", 2),
            ("outbox", 1),
            ("files", 1),
        ]:
            self.assertEqual(
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],
                expected * multiple,
            )
        content.collect(self.store, 0)
        self.assertEqual(len(list((self.root / "messages/bodies").iterdir())), expected)
        if not committed:
            return
        op = db.execute("SELECT id FROM outbox ORDER BY rowid DESC LIMIT 1").fetchone()[
            0
        ]
        attempt = sync.latest(db, op)
        self.assertEqual(
            attempt.status,
            "confirmed"
            if boundary == "output" or (boundary == "evidence" and after)
            else "started",
        )
        fake = Fake(self.root)
        accepted = boundary in ("output", "evidence") or (
            boundary == "remote" and after
        )
        self.assertEqual(
            fake.inspect(attempt).status, "confirmed" if accepted else "absent"
        )
        if boundary == "history":
            gaps = reader.status(self.store)["gaps"]
            high = db.execute("SELECT seq FROM project").fetchone()[0]
            self.assertEqual(any(a <= high <= b for a, b in gaps), not after)
        if boundary == "output":
            self.assertEqual((self.root / "output").exists(), after)
        final = settle(self.store, {"fake-github": fake}, POLICY, op)
        self.assertEqual(final.status, "confirmed")
        self.assertEqual(final.number, 1 if accepted else 2)
        with closing(sqlite3.connect(fake.path)) as remote:
            self.assertEqual(
                remote.execute(
                    "SELECT count(*) FROM posts WHERE operation=?", (op,)
                ).fetchone()[0],
                1,
            )
        if (self.root / "events/events.sqlite").exists():
            self.assertNotIn(
                b"secret body", (self.root / "events/events.sqlite").read_bytes()
            )

    def test_stopped_sender_and_pid_evidence(self):
        retry_fixture_writes(self.store)
        for accepted in (False, True):
            process = launch(self.root, "remote", accepted)
            pid = process.pid
            os.waitpid(pid, os.WUNTRACED)
            try:
                op = self.db.execute(
                    "SELECT id FROM outbox ORDER BY rowid DESC LIMIT 1"
                ).fetchone()[0]
                attempt = sync.latest(self.db, op)
                self.assertFalse(claims.gone(attempt.sender))
                self.assertTrue(claims.gone(attempt.sender.rsplit("/", 1)[0] + "/0"))
                self.assertTrue(claims.gone("other/" + attempt.sender.split("/", 1)[1]))
                with patch("os.readlink", side_effect=PermissionError):
                    self.assertFalse(claims.gone(attempt.sender))
                time.sleep(max(0, attempt.until - time.monotonic()))
                outcome = Fake(self.root).inspect(attempt)
                for _ in range(2):
                    current = sync.latest(self.db, op)
                    self.store.write(
                        lambda tx: sync.record(
                            tx,
                            current,
                            outcome,
                            POLICY,
                            inspect=True,
                            finished=claims.gone(attempt.sender),
                        )
                    )
                self.assertEqual(
                    sync.latest(self.db, op).status,
                    "confirmed" if accepted else "uncertain",
                )
                self.assertEqual(sync.latest(self.db, op).number, 1)
            finally:
                os.killpg(pid, signal.SIGCONT)
                process.wait(timeout=4)
            self.assertEqual(
                sync.latest(self.db, op).status,
                "confirmed" if accepted else "uncertain",
            )
            delivery.drain(self.store, {"fake-github": Fake(self.root)}, POLICY)
            self.assertEqual(sync.latest(self.db, op).status, "confirmed")

    def test_broken_history(self):
        row = self.store.write(lambda tx: tx.event("assignment.claimed", "subject"))
        history.record(self.root, [row])
        path = self.root / "events/events.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("BEGIN IMMEDIATE")
            history.record(self.root, [row])
        path.write_bytes(b"broken")
        history.record(self.root, [row])
        self.send()
        self.assertEqual(sum(reader.status(self.store)["losses"].values()), 2)
        path.unlink()
        history.record(self.root, [row])
        self.assertEqual(reader.page(self.root)["events"][0]["id"], row["id"])

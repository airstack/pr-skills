import json
import os
import time
from contextlib import chdir
from unittest.mock import patch

from aos.core import Failure
from aos.memory import files, workspaces
from aos.observe import log
from tests.test_logging import LoggingCase


class Memory(LoggingCase):
    def setUp(self):
        super().setUp()
        self.enterContext(chdir(self.cwd))
        self.layers["runtime"]["memory"] = dict(enabled=True, retention_days=30)
        self.base = self.root / "workspaces"
        self.body = self.cwd / "body"
        self.body.write_text("Private body\n")
        self.create = ("memory", "write", "review", "--description", "Private summary",
                       "--type", "learning", "--body-file", str(self.body))

    def start(self):
        result = self.cli("seat", "start", "director")
        self.assertIn("Workspace:", result["result"], result["warnings"])
        self.folder = next(self.base.glob("s*"))
        self.path = self.folder / "memory/review.md"

    def test_crud_readers_and_provenance(self):
        self.start()
        created = self.cli(*self.create)["result"]
        self.assertIn("Private summary", (self.folder / "MEMORY.md").read_text())
        self.assertIn("Private summary", self.cli("seat", "start", "director")["result"])
        for cmd in (("memory", "read", "review"), ("read", "workspace:memory/review.md")):
            result = self.cli(*cmd)
            self.assertIn("Private body", json.dumps(result))
            self.assertEqual(log.read(self.root, True)[0]["memory"]["reads"][0]["memory_id"], created["id"])
        self.assertIn("Private summary", json.dumps(self.cli("report", "session")))
        updated = self.cli(*self.create, "--if-revision", created["revision"])["result"]
        self.assertEqual(created["id"], updated["id"])
        self.assertNotEqual(created["revision"], updated["revision"])
        self.cli(*self.create, "--if-revision", created["revision"], status=3)
        self.cli("memory", "delete", "review", "--if-revision", updated["revision"])
        self.assertFalse(self.path.exists())
        self.assertNotIn("Private", json.dumps(log.read(self.root, True)))

    def test_retirement(self):
        self.start()
        self.cli(*self.create)
        self.cli("seat", "retire")
        self.assertIn("Private summary", json.dumps(self.cli("memory", "list", "--scope", "project")))
        with patch("time.time", return_value=time.time() + 31 * 86400):
            store = self.host.store
            workspaces.sweep(self.root, store.db, store.machine_id, 30, store=store)
        self.assertFalse(self.folder.exists())

    def test_disabled_preview_isolation_and_links(self):
        self.cli("seat", "start", "director", "--dry-run")
        self.assertFalse(self.base.exists())
        self.layers["runtime"]["memory"]["enabled"] = False
        self.cli("seat", "start", "director")
        self.assertFalse(self.base.exists())
        self.layers["runtime"]["memory"]["enabled"] = True
        self.start()
        self.path.symlink_to(self.body)
        with self.assertRaises(ValueError):
            files.load(self.path)
        self.assertIn("Repair", self.run_as("a", "memory", "list"))
        self.path.unlink()
        self.cli(*self.create)
        out = self.run_as("b", "seat", "start", "reviewer")
        self.assertNotIn("Private summary", out)
        self.assertNotIn(self.folder.name, out)

    def test_idle_fallback_and_resume(self):
        self.start()
        seat = self.folder.name
        now = time.time()
        old = now - 40*86400
        for p in [self.folder, *self.folder.rglob("*")]:
            os.utime(p, (old, old))
        self.db.execute("update seats set last_seen=? where id=?", (old, seat))
        def eligible():
            return workspaces.eligible(self.db, seat, self.folder, now-30*86400, self.host.store.machine_id)
        with patch("aos.core.waits.reachability", return_value="unknown"):
            self.assertFalse(eligible())
        with patch("aos.core.waits.reachability", return_value="missing"):
            self.assertTrue(eligible())
            self.db.execute("insert into assignments(id, claimant,status) values('x',?,'claimed')", (seat,))
            self.assertFalse(eligible())
            self.db.execute("delete from assignments where id='x'")
            (self.folder / "scratch" / "live").write_text("busy")
            self.assertFalse(eligible())
            self.cli("seat", "start", "director")
            self.assertFalse(eligible())

    def test_fenced_and_malformed(self):
        self.start()
        created = self.cli(*self.create)["result"]
        self.path.write_text("manual edit")
        self.cli(*self.create, "--if-revision", created["revision"], status=3)
        self.assertIn("Repair", self.run_as("a", "memory", "list"))
        self.run_as("b", "seat", "takeover", "@director-1")
        with self.assertRaises(Failure):
            self.run_as("a", *self.create)

    def test_child_is_fenced_and_hooks_cannot_write(self):
        from dataclasses import replace
        from aos.host import registry
        self.start()
        self.people["child"] = replace(self.people["a"], agent="child", child=True)
        with patch.object(registry, "in_hook", True), self.assertRaises(Failure):
            self.run_as("child", *self.create)
        self.assertFalse(self.path.exists())
        self.run_as("child", *self.create)
        self.assertTrue(self.path.exists())
        self.run_as("b", "seat", "takeover", "@director-1")
        with self.assertRaises(Failure):
            self.run_as("child", "memory", "write", "new", "--description", "x", "--body-file", str(self.body))
        self.assertFalse((self.path.parent / "new.md").exists())

    def test_successor_and_scope_isolation(self):
        self.start()
        self.cli(*self.create)
        out = self.run_as("b", "seat", "start", "director")
        self.assertIn("Earlier director", out)
        self.assertNotIn("Private summary", out)
        out = self.run_as("c", "seat", "start", "director", "--board", "second")
        self.assertNotIn("Earlier director", out)
        out = self.run_as("c", "report", "session", "--since", "2020-01-01T00:00:00Z")
        self.assertNotIn("Private summary", out)
        for _ in range(2):
            out = self.run_as("b", "report", "session", "--since", "2020-01-01T00:00:00Z")
            self.assertEqual(out.count("Private summary"), 1)

    def test_workspace_reads_keep_partial_evidence(self):
        self.start()
        self.cli(*self.create)
        from aos.host.cli import main
        from io import StringIO
        from contextlib import redirect_stdout, redirect_stderr
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertNotEqual(main(["read", "workspace:memory/review.md", "workspace:gone"]), 0)
        readings = log.read(self.root, True)[0]["memory"]["reads"]
        self.assertIn("memory_id", readings[0])
        self.assertEqual(readings[1]["error"], "not_found")

    def test_machine_primary_checkout(self):
        from aos.docs.reader import read
        from aos.docs.roots import Roots

        self.layers["runtime"]["memory"]["enabled"] = False
        spec = "machine:AGENTS.local.md"
        _, failed, facts = read(self.cwd, [spec, "workspace:notes.md"], 3, 25000)
        self.assertTrue(failed)
        self.assertEqual([f["error"] for f in facts], ["not_found", "memory_disabled"])
        (self.cwd / "AGENTS.local.md").write_text("Primary only")
        self.assertEqual(read(self.cwd, [spec], 3, 25000)[2][0]["error"], "machine_file_must_be_ignored")
        (self.cwd / ".gitignore").write_text("AGENTS.local.md\n")
        linked = self.cwd.parent / "another"
        linked.mkdir()
        (linked / "AGENTS.local.md").write_text("Linked only")
        with chdir(linked), patch("aos.host.config.git_layout",
                                   return_value=(self.cwd / ".git", linked / ".git", linked)):
            data, failed, _ = read(Roots.current(), [spec], 3, 25000)
            self.assertFalse(failed, data)
            self.assertIn("Primary only", str(data))
            self.assertNotIn("Linked only", str(data))

    def test_disabled_no_create_and_private_workspace_safety(self):
        self.start()
        self.cli(*self.create)
        self.path.unlink()
        self.path.hardlink_to(self.body)
        with self.assertRaises(ValueError):
            files.load(self.path)
        with files.locked(self.folder):
            with self.assertRaises(BlockingIOError), files.locked(self.folder, timeout=0):
                pass

    def test_released_scope_in_window(self):
        self.start()
        seat = self.folder.name
        self.db.execute("insert into assignments(id,board,lane,status) values('a','main','x','pending')")
        self.db.execute("insert into assignment_scopes values('a','pr:17')")
        self.db.execute("insert into assignment_changes values('a','ev1',1,'claimed',null,?,null)", (seat,))
        self.db.execute("insert into assignment_changes values('a','ev2',5,'pending',?,null,null)", (seat,))
        self.assertIn('pr:17', workspaces.scopes(self.db, seat, (2, 6)))
        self.assertNotIn('pr:17', workspaces.scopes(self.db, seat, (5, 6)))

    def test_large_scratch_and_interrupted_prune(self):
        self.start()
        self.cli(*self.create)
        self.cli("seat", "retire")
        for n in range(3000):
            (self.folder / "scratch" / str(n)).touch()
        store = self.host.store
        with patch("time.time", return_value=time.time() + 31 * 86400):
            from aos.core.store import Tx
            # Force rollback after the rename, then simulate interrupted removal.
            with patch.object(Tx, "flush", side_effect=[Failure("BUDGET", elapsed=0.02), None]) as flush, (
                patch("aos.memory.workspaces.shutil.rmtree", side_effect=OSError)
            ):
                workspaces.sweep(self.root, store.db, store.machine_id, 30, store=store)
            self.assertEqual(flush.call_count, 2)
            self.assertTrue(next(self.base.glob(".prune-*/memory/review.md")).is_file())
            workspaces.sweep(self.root, store.db, store.machine_id, 30, store=store)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_thread_retention_samples(self):
        self.start()
        store = self.host.store
        seat = self.folder.name
        now = time.time()
        old = now - 35 * 86400
        for p in [self.folder, *self.folder.rglob("*")]:
            os.utime(p, (old, old))
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (old, seat))
        self.db.execute("INSERT INTO threads(seat,provider,thread) VALUES(?, 't3', 'gone')", (seat,))
        for state, sample, expected in (("missing", old, True), ("archived", now-601, True),
                                        ("dormant", now-601, True), ("archived", old, False),
                                        ("working", now, False)):
            self.db.execute("UPDATE threads SET availability=?, refreshed_at=? WHERE seat=?", (state, sample, seat))
            self.assertEqual(workspaces.sweep(self.root, self.db, store.machine_id, 30), int(expected), state)

    def test_owner_claim_after_start_and_replacement(self):
        self.start()
        self.run_as("b", "seat", "start", "owner")
        self.run_as("b", "pr", "claim", "17")
        self.run_as("b", *self.create)
        key = self.row("SELECT id FROM assignments WHERE claimant=?", self.token("b").seat)[0]
        self.db.execute("INSERT INTO assignment_scopes VALUES(?, 'issue:8')", (key,))
        self.run_as("b", "board", "release", key)
        out = self.run_as("c", "seat", "start", "owner", "--assignment", key)
        self.assertIn("Earlier owner", out)
        self.assertIn("memory list --seat " + self.alias("b"), out)
        self.assertNotIn("Private summary", out)

    def test_cross_seat_resume(self):
        import shlex
        self.start()
        self.cli(*self.create)
        self.run_as("b", "seat", "start", "reviewer")
        self.body.write_text(("other seat " * 8 + "\n") * 360 + "Last line\n")
        self.run_as("b", *self.create)
        data = self.cli("memory", "read", "--seat", self.alias("b"), "review")["result"]
        command = data["blocks"][0]["truncated"]["next"]
        self.assertIn(command, data["lines"][-1])
        self.assertIn("--seat " + self.token("b").seat, command)
        rest = self.run_as("a", *shlex.split(command)[1:])
        self.assertIn("Last line", rest)
        self.assertNotIn("Private body", rest)

    def test_mutations_retry_after_filesystem_step(self):
        from aos.core.store import Tx
        self.start()
        original = Tx.flush
        retries = []

        def interrupt(tx):
            original(tx)
            if tx.events and tx.events[0]["type"].startswith("memory.") and tx.call not in retries:
                retries.append(tx.call)
                raise Failure("BUDGET", elapsed=0.02)

        with patch.object(Tx, "flush", interrupt):
            note = self.cli(*self.create)["result"]
            self.assertIn("Private summary", (self.folder / "MEMORY.md").read_text())
            self.cli("memory", "delete", "review", "--if-revision", note["revision"])
        self.assertEqual(len(retries), 2)
        self.assertFalse(self.path.exists())
        self.assertNotIn("Private summary", (self.folder / "MEMORY.md").read_text())

    def test_failed_history_write_reports_the_changed_file(self):
        from aos.core.store import Tx
        self.start()
        original = Tx.flush

        def interrupt(tx):
            original(tx)
            if tx.events and tx.events[0]["type"].startswith("memory."):
                raise Failure("BUDGET", elapsed=0.3, next="The database did not change")

        with patch.object(Tx, "flush", interrupt):
            error = self.cli(*self.create, status=75)
        self.assertIn("The memory file changed", json.dumps(error))
        self.assertNotIn("The database did not change", json.dumps(error))
        self.assertTrue(self.path.is_file())

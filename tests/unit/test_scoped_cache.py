"""Offline scoped observation, refresh and local delivery behavior."""

import sqlite3
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from aos.plugins.scoped.cache import Cache, Observation
from aos.plugins.scoped.state import STATE_ID, STATE_VERSION

_REPO = "github.com/R_1"
_PR = "pr/203"


class ScopedCache(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "private" / "state.sqlite"
        self.cache = Cache(self.path, _REPO)

    def seed(self):
        first = self.cache.begin_refresh(_PR, now=1, max_age=5)
        self.assertEqual(first.state, "owner")
        value = Observation({"work": [203]}, 1, "e1")
        self.assertTrue(self.cache.finish_refresh(first, value))
        return value

    def test_linked_checkout_sees_refresh_and_timers_without_managed_store(self):
        def git(*args):
            subprocess.run(
                ["git", "-C", self.root, "-c", "core.hooksPath=/dev/null", *args],
                capture_output=True,
                check=True,
            )

        git("init")
        git(
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--allow-empty",
            "-m",
            "seed",
        )
        git("worktree", "add", "--detach", "linked")
        self.cache = Cache.for_checkout(self.root, _REPO)
        value = self.seed()
        self.assertTrue(self.cache.set_timer(_PR, "ready", 10, earliest=True))
        linked = Cache.for_checkout(self.root / "linked", _REPO)
        self.assertEqual(linked.path, self.root.resolve() / ".git/aos/state.sqlite")
        self.assertEqual(linked.observation(_PR), value)
        self.assertTrue(linked.set_timer(_PR, "ready", 20, earliest=True))
        self.assertEqual(linked.timer(_PR, "ready"), 10)
        self.assertTrue(linked.set_timer(_PR, "ready", 8, earliest=True))
        self.assertEqual(self.cache.timer(_PR, "ready"), 8)
        # state.sqlite lives in .git/aos/; no old aos-scoped-v1 directory created
        self.assertFalse((self.root / ".git/aos-scoped-v1").exists())
        self.assertTrue((self.root / ".git/aos/state.sqlite").exists())

    def test_ten_observers_share_one_refresh_and_can_write_while_fetching(self):
        self.seed()
        start = Barrier(10)

        def read(_):
            cache = Cache(self.path, _REPO)
            start.wait(timeout=5)
            return cache.begin_refresh(_PR, now=6, max_age=5)

        with ThreadPoolExecutor(max_workers=10) as pool:
            claims = list(pool.map(read, range(10)))
        self.assertCountEqual([c.state for c in claims], ["owner"] + ["busy"] * 9)
        owner = next(c for c in claims if c.state == "owner")
        self.assertTrue(self.cache.save_receipt("attempt", {"status": "pending"}))
        self.assertEqual(owner.previous.etag, "e1")
        self.assertTrue(
            self.cache.finish_refresh(owner, Observation(owner.previous.facts, 6, "e1"))
        )
        for _ in range(10):
            self.assertEqual(
                self.cache.begin_refresh(_PR, now=10, max_age=5).state, "cached"
            )

    def test_dead_owner_late_response_and_incomplete_read(self):
        value = self.seed()
        late = self.cache.begin_refresh(_PR, now=6, max_age=5)
        pending = self.cache.begin_refresh(_PR, now=7, max_age=5)
        self.assertEqual(pending.previous, value)
        retry = self.cache.begin_refresh(_PR, now=pending.retry_at, max_age=5)
        self.assertEqual(retry.state, "owner")
        self.assertTrue(self.cache.finish_refresh(retry, None))
        self.assertEqual(self.cache.observation(_PR), value)
        recovered = self.cache.begin_refresh(_PR, now=pending.retry_at, max_age=5)
        empty = Observation({"work": []}, pending.retry_at)
        self.assertTrue(self.cache.finish_refresh(recovered, empty))
        self.assertFalse(self.cache.finish_refresh(late, value))
        self.assertEqual(self.cache.observation(_PR), empty)

    def test_namespaces_and_private_data(self):
        value = self.seed()
        sha = "a" * 40
        self.assertFalse(self.cache.save_revision(sha[:7], "v1", {}))
        self.assertTrue(self.cache.save_revision(sha, "v1", {"pass": True}))
        self.assertIsNone(self.cache.revision(sha, "v2"))
        self.assertEqual(self.cache.revision(sha, "v1"), {"pass": True})
        self.assertTrue(self.cache.save_receipt(_PR, {"write": "unknown"}))
        self.assertTrue(self.cache.save_routing(_PR, {"body": "private"}))
        self.assertEqual(self.cache.receipt(_PR), {"write": "unknown"})
        self.assertEqual(self.cache.routing(_PR), {"body": "private"})
        self.assertEqual(self.cache.observation(_PR), value)
        other = Cache(self.path, "other/R_1")
        self.assertIsNone(other.observation(_PR))
        self.assertIsNone(other.revision(sha, "v1"))
        self.assertIsNone(other.receipt(_PR))
        self.assertIsNone(other.routing(_PR))

    def test_delivery_is_local_to_observer_scope_decision_and_deadline(self):
        args = (_PR, "session", "ready")
        self.assertTrue(self.cache.delivered(*args, remind=9))
        self.assertTrue(Cache(self.path, _REPO).suppressed(*args, now=8))
        self.assertFalse(self.cache.suppressed(*args, now=9))
        self.assertFalse(self.cache.suppressed("lane", "session", "ready", now=8))
        self.assertFalse(self.cache.suppressed(_PR, "new", "ready", now=8))
        self.assertFalse(self.cache.suppressed(_PR, "session", "changed", now=8))
        self.assertFalse(self.cache.delivered(_PR, "", "ready", remind=9))
        self.assertTrue(self.cache.lost_delivery(*args))
        self.assertFalse(self.cache.suppressed(*args, now=8))
        self.assertTrue(self.cache.delivered(*args, remind=9))
        self.path.unlink()
        self.assertFalse(self.cache.suppressed(*args, now=8))
        self.seed()

    def test_read_only_keeps_last_facts_and_reports_unsaved_receipt(self):
        value = self.seed()
        connect = sqlite3.connect
        with patch(
            "sqlite3.connect",
            side_effect=lambda path, **kwargs: connect(
                path.as_uri() + "?mode=ro", uri=True, **kwargs
            ),
        ):
            self.assertFalse(self.cache.save_receipt("attempt", {"state": "pending"}))
            self.assertIsNotNone(self.cache.error)
            self.assertEqual(self.cache.observation(_PR), value)
            self.assertEqual(
                self.cache.begin_refresh(_PR, now=9, max_age=5).state, "direct"
            )
        self.assertIsNone(self.cache.receipt("attempt"))

    def test_contention_and_unavailable_storage_allow_direct_refresh(self):
        # In WAL mode, readers are not blocked by write transactions, but
        # begin_refresh needs BEGIN IMMEDIATE which still fails under EXCLUSIVE.
        self.seed()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN EXCLUSIVE")
            self.assertEqual(
                self.cache.begin_refresh(_PR, now=7, max_age=5).state, "direct"
            )
            self.assertIsNotNone(self.cache.error)
        self.assertIsNotNone(self.cache.observation(_PR))
        missing = Cache.for_checkout(self.root, _REPO)
        self.assertFalse(missing.set_timer(_PR, "ready", 9))
        self.assertEqual(missing.begin_refresh(_PR, now=8, max_age=5).state, "direct")

    def test_corrupt_rows_are_replaced_and_newer_schema_left_alone(self):
        self.seed()
        for invalid in ("{", "[]"):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE observations SET payload=?", (invalid,))
            self.assertIsNone(self.cache.observation(_PR))
            self.assertIsNotNone(self.cache.error)
            self.seed()
        # Foreign database (wrong application_id or version) must be left untouched.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(f"PRAGMA user_version={STATE_VERSION + 1}")
        before = self.path.read_bytes()
        self.assertIsNone(self.cache.observation(_PR))
        self.assertFalse(self.cache.save_receipt("test", {}))
        self.assertEqual(before, self.path.read_bytes())
        self.path.write_bytes(b"corrupt")
        self.assertFalse(self.cache.set_timer(_PR, "ready", 1))

    def test_state_database_has_correct_identity(self):
        self.seed()
        with closing(sqlite3.connect(self.path)) as db:
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            jm = db.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(app_id, STATE_ID)
        self.assertEqual(version, STATE_VERSION)
        self.assertEqual(jm, "wal")

    def test_recover_interrupted_wal_switch_and_trace_only_real_claims(self):
        self.seed()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete"
            )
        with patch("aos.plugins.scoped.cache._emit_commit") as commit:
            for expected in ("owner", "busy"):
                self.assertEqual(
                    self.cache.begin_refresh("another", now=8, max_age=5).state,
                    expected,
                )
            commit.assert_called_once_with()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_foreign_database_blocked_even_with_matching_user_version(self):
        # Create a plain database that has user_version=1 but no application_id.
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(f"PRAGMA user_version={STATE_VERSION}")
        self.path.chmod(0o600)
        with patch("sqlite3.connect") as connect:
            self.assertIsNone(self.cache.observation(_PR))
            connect.assert_not_called()
        self.assertEqual(self.cache.error, "foreign database")
        self.assertFalse(self.cache.save_receipt("x", {}))

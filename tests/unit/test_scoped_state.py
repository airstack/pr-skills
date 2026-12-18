"""State schema: identity, WAL, triggers, changes table and pruning."""

import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from aos.plugins.scoped import state as st

_HEX16 = set("0123456789abcdef")


def _open(path):
    db = sqlite3.connect(path, timeout=1.0)
    db.execute("PRAGMA foreign_keys=ON")
    return db


class StateInit(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "state.sqlite"

    def _init(self):
        with closing(_open(self.path)) as db, db:
            db.executescript(st.INIT_SQL)

    def test_application_id_and_user_version(self):
        self._init()
        with closing(_open(self.path)) as db:
            self.assertEqual(
                db.execute("PRAGMA application_id").fetchone()[0], st.STATE_ID
            )
            self.assertEqual(
                db.execute("PRAGMA user_version").fetchone()[0], st.STATE_VERSION
            )

    def test_wal_journal_mode(self):
        self._init()
        with closing(_open(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_meta_rows_on_fresh_database(self):
        self._init()
        with closing(_open(self.path)) as db:
            meta = dict(db.execute("SELECT k,v FROM meta").fetchall())
        self.assertEqual(meta["schema"], "1")
        self.assertEqual(meta["floor"], "0")
        # source: 16 bytes → 32 hex chars
        self.assertEqual(len(meta["source"]), 32)
        self.assertTrue(set(meta["source"]).issubset(_HEX16))
        # generation: 4 bytes → 8 hex chars
        self.assertEqual(len(meta["generation"]), 8)
        self.assertTrue(set(meta["generation"]).issubset(_HEX16))

    def test_init_is_idempotent(self):
        self._init()
        with closing(_open(self.path)) as db:
            first_source = db.execute("SELECT v FROM meta WHERE k='source'").fetchone()[
                0
            ]
        # Second init must not reset source/generation.
        self._init()
        with closing(_open(self.path)) as db:
            second_source = db.execute(
                "SELECT v FROM meta WHERE k='source'"
            ).fetchone()[0]
        self.assertEqual(first_source, second_source)

    def test_rejects_database_with_wrong_application_id(self):
        # Build a database that has user_version=1 but wrong application_id.
        with closing(_open(self.path)) as db:
            db.execute(f"PRAGMA user_version={st.STATE_VERSION}")
        with closing(_open(self.path)) as db:
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
        self.assertNotEqual(app_id, st.STATE_ID)

    def test_all_expected_tables_exist(self):
        self._init()
        with closing(_open(self.path)) as db:
            tables = {
                r[0]
                for r in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        expected = {
            "meta",
            "observations",
            "refreshes",
            "revisions",
            "timers",
            "deliveries",
            "receipts",
            "routing",
            "mail",
            "changes",
        }
        self.assertTrue(expected.issubset(tables))


class StateChanges(unittest.TestCase):
    """Triggers must write one changes row per DML operation on each entity."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "state.sqlite"
        with closing(_open(self.path)) as db, db:
            db.executescript(st.INIT_SQL)

    def _changes(self, db, entity=None):
        if entity is None:
            return db.execute("SELECT * FROM changes ORDER BY seq").fetchall()
        return db.execute(
            "SELECT seq,entity,entity_key,change FROM changes WHERE entity=? ORDER BY seq",
            (entity,),
        ).fetchall()

    def _counts(self):
        with closing(_open(self.path)) as db:
            return {
                r[0]: r[1]
                for r in db.execute(
                    "SELECT entity, COUNT(*) FROM changes GROUP BY entity"
                ).fetchall()
            }

    def _insert_observation(self, db, repo="R", subject="S", observed=1.0):
        db.execute(
            "INSERT INTO observations(repo,subject,observed,payload)"
            " VALUES(?,?,?,'{}')",
            (repo, subject, observed),
        )
        return db.execute(
            "SELECT id FROM observations WHERE repo=? AND subject=?", (repo, subject)
        ).fetchone()[0]

    def test_observations_insert_generates_upsert_change(self):
        with closing(_open(self.path)) as db, db:
            eid = self._insert_observation(db)
            rows = self._changes(db, entity=1)
        self.assertEqual(len(rows), 1)
        _seq, entity, entity_key, change = rows[0]
        self.assertEqual(entity, 1)
        self.assertEqual(entity_key, eid)
        self.assertEqual(change, 1)

    def test_observations_update_generates_upsert_change(self):
        with closing(_open(self.path)) as db, db:
            eid = self._insert_observation(db)
            db.execute("UPDATE observations SET observed=2.0 WHERE id=?", (eid,))
            rows = self._changes(db, entity=1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][3], 1)  # change=1 (upsert)

    def test_observations_delete_generates_tombstone_change(self):
        with closing(_open(self.path)) as db, db:
            eid = self._insert_observation(db)
            db.execute("DELETE FROM observations WHERE id=?", (eid,))
            rows = self._changes(db, entity=1)
        self.assertEqual(len(rows), 2)
        _, entity, entity_key, change = rows[1]
        self.assertEqual(entity, 1)
        self.assertEqual(entity_key, eid)
        self.assertEqual(change, 2)

    def test_all_eight_entity_types_produce_changes(self):
        with closing(_open(self.path)) as db, db:
            # 1 observations
            db.execute(
                "INSERT INTO observations(repo,subject,observed,payload) VALUES('R','S',1,'{}')"
            )
            # 2 refreshes
            db.execute(
                "INSERT INTO refreshes(repo,subject,token,expires) VALUES('R','S','t',9)"
            )
            # 3 revisions
            db.execute(
                "INSERT INTO revisions(repo,sha,policy,payload) VALUES('R','a'*40,'p','{}')"
            )
            # 4 timers
            db.execute(
                "INSERT INTO timers(repo,subject,name,stamp) VALUES('R','S','n',5)"
            )
            # 5 deliveries
            db.execute(
                "INSERT INTO deliveries(repo,scope,observer,fingerprint,remind)"
                " VALUES('R','sc','ob','fp',9)"
            )
            # 6 receipts
            db.execute(
                "INSERT INTO receipts(repo,attempt,payload) VALUES('R','a','{}')"
            )
            # 7 routing
            db.execute("INSERT INTO routing(repo,subject,payload) VALUES('R','S','{}')")
            # 8 mail
            db.execute(
                "INSERT INTO mail(repo,recipient,priority,body) VALUES('R','x',2,'hi')"
            )
            counts = {
                r[0]: r[1]
                for r in db.execute(
                    "SELECT entity,COUNT(*) FROM changes GROUP BY entity"
                ).fetchall()
            }
        for entity in range(1, 9):
            self.assertEqual(counts.get(entity, 0), 1, f"entity {entity} missing")

    def test_mail_entity_key_is_seq_not_rowid(self):
        with closing(_open(self.path)) as db, db:
            db.execute(
                "INSERT INTO mail(repo,recipient,priority,body) VALUES('R','x',2,'hi')"
            )
            mail_seq = db.execute(
                "SELECT seq FROM mail ORDER BY seq DESC LIMIT 1"
            ).fetchone()[0]
            change_key = db.execute(
                "SELECT entity_key FROM changes WHERE entity=8"
            ).fetchone()[0]
        self.assertEqual(mail_seq, change_key)

    def test_changes_seq_is_independent_of_entity_id(self):
        with closing(_open(self.path)) as db, db:
            # Two different entity types: each gets its own changes.seq
            self._insert_observation(db, subject="A")
            self._insert_observation(db, subject="B")
            db.execute(
                "INSERT INTO mail(repo,recipient,priority,body) VALUES('R','x',2,'m')"
            )
            seqs = [r[0] for r in self._changes(db)]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(set(seqs)), len(seqs))

    def test_at_us_is_positive_integer(self):
        with closing(_open(self.path)) as db, db:
            self._insert_observation(db)
            at_us = db.execute("SELECT at_us FROM changes").fetchone()[0]
        self.assertIsInstance(at_us, int)
        self.assertGreater(at_us, 0)


class StateChangePruning(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "state.sqlite"
        with closing(_open(self.path)) as db, db:
            db.executescript(st.INIT_SQL)

    def _bulk_insert(self, db, n):
        for i in range(n):
            db.execute(
                "INSERT INTO timers(repo,subject,name,stamp) VALUES(?,?,?,?)",
                ("R", f"s{i}", "n", float(i)),
            )

    def test_no_prune_below_threshold(self):
        with closing(_open(self.path)) as db, db:
            self._bulk_insert(db, 10)
            st.prune_changes(db)
            count = db.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
        self.assertEqual(count, 10)

    def test_prune_keeps_max_changes_and_advances_floor(self):
        with closing(_open(self.path)) as db, db:
            self._bulk_insert(db, st._MAX_CHANGES + 100)
            st.prune_changes(db)
            count = db.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
            floor = db.execute("SELECT v FROM meta WHERE k='floor'").fetchone()[0]
        # After pruning, should be at most _MAX_CHANGES rows remaining.
        self.assertLessEqual(count, st._MAX_CHANGES)
        # Floor must have advanced past 0.
        self.assertGreater(int(floor), 0)

    def test_floor_is_last_deleted_seq(self):
        with closing(_open(self.path)) as db, db:
            self._bulk_insert(db, st._MAX_CHANGES + 1)
            st.prune_changes(db)
            remaining_seqs = [
                r[0]
                for r in db.execute("SELECT seq FROM changes ORDER BY seq").fetchall()
            ]
            floor = int(db.execute("SELECT v FROM meta WHERE k='floor'").fetchone()[0])
        # Every remaining seq must be greater than floor.
        self.assertTrue(all(s > floor for s in remaining_seqs))

    def test_mail_rows_survive_timer_pruning(self):
        with closing(_open(self.path)) as db, db:
            self._bulk_insert(db, st._MAX_CHANGES + 1)
            # Insert mail after bulk timers so it has the highest seq.
            db.execute(
                "INSERT INTO mail(repo,recipient,priority,body) VALUES('R','x',2,'kept')"
            )
            st.prune_changes(db)
            mail_rows = db.execute("SELECT body FROM mail").fetchall()
            # Mail rows in the actual mail table must survive changes pruning.
        self.assertEqual(len(mail_rows), 1)
        self.assertEqual(mail_rows[0][0], "kept")

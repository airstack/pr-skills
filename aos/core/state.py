"""Private SQLite adapter. Only revision checks and indexed updates run under the writer."""

from contextlib import contextmanager
from time import monotonic, time_ns
from uuid import uuid4

import msgspec

from .api import Refused, encode


class Conflict(Exception):
    pass


class State:
    def __init__(self, db, pin):
        self.db = db
        if db.execute("PRAGMA query_only").fetchone()[0]:
            self.load()
            return
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS authority(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                fleet TEXT, producer TEXT, epoch INTEGER, pin TEXT, rev INTEGER);
            CREATE TABLE IF NOT EXISTS resource(
                key TEXT PRIMARY KEY, rev INTEGER NOT NULL, body BLOB) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS receipt(
                key BLOB PRIMARY KEY, rev INTEGER, refs BLOB, result BLOB) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS current_receipt ON receipt(rev) WHERE refs IS NOT NULL;
        """)
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='delivery_version'"
        ).fetchone():
            # Acks can change pending work without advancing the domain revision.
            # The writer verifies one counter instead of rescanning every waiter.
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS delivery_version(singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL)"
                )
                db.execute("INSERT OR IGNORE INTO delivery_version VALUES(1,0)")
                for action in ("INSERT", "DELETE", "UPDATE"):
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS pending_{action} AFTER {action} ON pending
                        BEGIN UPDATE delivery_version SET revision=revision+1; END""")
        if not db.execute("SELECT 1 FROM authority").fetchone():
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO authority VALUES(1,?,?,1,?,0)",
                    (str(uuid4()), str(uuid4()), pin),
                )
        self.load()

    @classmethod
    def reader(cls, db):
        """Attach to an existing authority snapshot without initializing a writer."""
        state = cls.__new__(cls)
        state.db = db
        state.load()
        return state

    def load(self):
        row = self.db.execute(
            "SELECT fleet,producer,epoch,pin FROM authority"
        ).fetchone()

        if row is None:
            raise Refused("fleet.missing_authority")
        self.fleet, self.producer, self.epoch, self.pin = row

    def read(self, key):
        return read_resource(self.db, key)

    def keys(self, prefix, after, limit):
        return [
            key
            for (key,) in self.db.execute(
                "SELECT key FROM resource WHERE key>? AND key<? AND body IS NOT NULL ORDER BY key LIMIT ?",
                (after or prefix, prefix[:-1] + "0", limit),
            )
        ]

    def scan(self, prefix):
        return self.db.execute(
            "SELECT key,rev,body FROM resource WHERE key>=? AND key<?",
            (prefix, prefix[:-1] + "0"),
        ).fetchall()

    def delivery_version(self):
        return self.db.execute("SELECT revision FROM delivery_version").fetchone()[0]

    def deliveries(self):
        from uuid import UUID

        import msgspec

        rows = []
        for token, scope, raw, rev in self.db.execute("""
            SELECT p.id,p.scope,f.body,coalesce(r.rev,0)
            FROM pending p JOIN fact f USING(key)
            LEFT JOIN resource r ON r.key=substr(p.key,6,instr(p.key,'#')-6)
            WHERE p.key GLOB 'wake/*' ORDER BY p.rowid
        """):
            signal = msgspec.json.decode(raw)
            rows.append(
                {
                    "id": str(UUID(bytes=token)),
                    "scope": scope,
                    "subject": signal["subject"],
                    "reason": signal["reason"],
                    "rev": rev,
                    "at_ms": signal.get("at_ms", 0),
                }
            )
        return self.delivery_version(), rows

    def pending(self, subject):
        prefix = "wake/" + subject
        return (
            self.db.execute(
                "SELECT 1 FROM pending WHERE key>=? AND key<? LIMIT 1",
                (prefix + "#", prefix + "$"),
            ).fetchone()
            is not None
        )

    def receipt(self, key):
        return self.db.execute(
            "SELECT rev,refs,result FROM receipt WHERE key=?", (bytes.fromhex(key),)
        ).fetchone()

    @contextmanager
    def writing(self, deadline):
        left = int((deadline - monotonic()) * 1000)
        if left <= 0:
            raise TimeoutError
        with self.db as db:
            db.execute(f"PRAGMA busy_timeout={left}")
            db.execute("BEGIN IMMEDIATE")
            if monotonic() >= deadline:
                raise TimeoutError
            yield db

    def superseded(self, ctx):
        """Plan receipt disposal on the same snapshot as the resource updates."""
        revisions = {ctx.seen[k] for k in ctx.changes} - {0}
        for rev in revisions:
            for key, refs in self.db.execute(
                "SELECT key,refs FROM receipt WHERE rev=? AND refs IS NOT NULL", (rev,)
            ):
                # Derived markers may share a revision without invalidating a result.
                if any(k in ctx.changes for k in msgspec.json.decode(refs)):
                    yield (key,)

    def commit(self, ctx, key, result, signals, deadline, *, superseded=()):
        with self.writing(deadline) as db:
            if (
                ctx.delivery_version is not None
                and ctx.delivery_version != self.delivery_version()
            ):
                raise Conflict
            for subject, present in ctx.pending_checks.items():
                if self.pending(subject) != present:
                    raise Conflict
            for prefix, revision in ctx.ranges.items():
                current = db.execute(
                    "SELECT coalesce(max(rev),0) FROM resource WHERE key>=? AND key<?",
                    (prefix, prefix[:-1] + "0"),
                ).fetchone()[0]
                if current != revision:
                    raise Conflict
            for name, expected in ctx.seen.items():
                row = db.execute(
                    "SELECT rev FROM resource WHERE key=?", (name,)
                ).fetchone()
                if (row[0] if row else 0) != expected:
                    raise Conflict
            row = db.execute(
                "UPDATE authority SET rev=rev+1 WHERE epoch=? AND pin=? AND fleet=? RETURNING rev",
                (self.epoch, self.pin, self.fleet),
            ).fetchone()
            if not row:
                raise Conflict
            rev = row[0]
            db.executemany(
                "INSERT INTO resource VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET rev=excluded.rev,body=excluded.body",
                ((name, rev, body) for name, body in ctx.changes.items()),
            )
            # A subject has one current set of hints. Retire its previous
            # recipients atomically, including hints consumed by a domain read.
            # '#' cannot occur in a resource name. Both scans use key indexes.
            for subject in ctx.changes.keys() | {s for _, s, _, _ in signals}:
                start = "wake/" + subject
                bounds = (start + "#", start + "$")
                db.execute("DELETE FROM pending WHERE key>=? AND key<?", bounds)
                db.execute("DELETE FROM fact WHERE key>=? AND key<?", bounds)
            # Remove only this terminal recipient. A shared subject can still
            # have unacknowledged deliveries for other seats.
            for scope in ctx.retire_scopes:
                db.execute(
                    "DELETE FROM fact WHERE key IN (SELECT key FROM pending WHERE scope=? AND key GLOB 'wake/*')",
                    (scope,),
                )
                db.execute(
                    "DELETE FROM pending WHERE scope=? AND key GLOB 'wake/*'", (scope,)
                )
            for scope in ctx.rotate_scopes:
                rows = db.execute(
                    "SELECT id FROM pending WHERE scope=?", (scope,)
                ).fetchall()
                db.executemany(
                    "UPDATE pending SET id=? WHERE id=?",
                    ((uuid4().bytes, token) for (token,) in rows),
                )
            for token, subject, scope, body in signals:
                fact = "wake/" + subject + "#" + token.hex
                db.execute("INSERT INTO fact(key,body) VALUES(?,?)", (fact, body))
                db.execute(
                    "INSERT INTO pending VALUES(?,?,?)", (token.bytes, fact, scope)
                )
            if superseded:
                db.executemany(
                    "UPDATE receipt SET refs=NULL,result=NULL WHERE key=?", superseded
                )
            if key is not None:
                db.execute(
                    "INSERT INTO receipt VALUES(?,?,?,?)",
                    (
                        bytes.fromhex(key),
                        rev,
                        encode(sorted(ctx.changes.keys() - ctx.derived)),
                        result,
                    ),
                )
            if (
                ctx.valid_until_ms is not None
                and time_ns() // 1_000_000 >= ctx.valid_until_ms
            ):
                raise Refused("lease_expired")
            if monotonic() >= deadline:
                raise TimeoutError
        return rev

    def describe(self):
        rev = self.db.execute("SELECT rev FROM authority").fetchone()[0]
        return {
            "aos": 1,
            "fleet": self.fleet,
            "producer": self.producer,
            "epoch": self.epoch,
            "pin": self.pin,
            "rev": rev,
        }

    def export(self, after="", limit=50):
        import msgspec

        if not 1 <= limit <= 100:
            raise ValueError("invalid page size")
        with self.db as db:
            db.execute("BEGIN")
            meta = self.describe()
            rows = db.execute(
                "SELECT key,rev,body FROM resource WHERE key>? AND body IS NOT NULL ORDER BY key LIMIT ?",
                (after, limit + 1),
            ).fetchall()
        return {
            **meta,
            "resources": [
                {"key": k, "rev": r, "value": msgspec.json.decode(v)}
                for k, r, v in rows[:limit]
            ],
            "after": rows[limit - 1][0] if len(rows) > limit else None,
        }


def read_resource(db, key):
    return db.execute(
        "SELECT rev,body FROM resource WHERE key=?", (key,)
    ).fetchone() or (0, None)

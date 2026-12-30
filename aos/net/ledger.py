"""The server reserves. Only a worker may turn a reservation into a run."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import time

from aos.core import Failure, claims
from aos.host.projects import save
from . import DAY, PAGES, read

CAPACITY = 256 << 20


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def key(machine, ident):
    if not re.fullmatch("[0-9a-f]{32}", ident):
        raise ValueError("Invalid call ID")
    return machine + "-" + ident


def write_window(call):
    # Allow the encoded upload at the same minimum rate as the HTTP client.
    return 30 + len(call.get("body", ""))/15000


def ended(process):
    if claims.gone(process):
        return True
    _, namespace, pid, ticks = process.split("/")
    try:
        if os.readlink("/proc/self/ns/pid") != namespace:
            return False
        stat = (Path("/proc") / str(int(pid)) / "stat").read_bytes().rsplit(b")", 1)[1].split()
        return stat[19] != ticks.encode() or stat[0] in (b"Z", b"X")
    except FileNotFoundError:
        return True
    except OSError:
        return False


class Ledger:
    def __init__(self, root, clock=time.time, *, initialize=True):
        self.root, self.clock = root, clock
        self.results = root / "results"
        if not initialize:
            return
        self.results.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(self.root / "calls.sqlite", timeout=3)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS calls(
                  id TEXT PRIMARY KEY, hash TEXT, project TEXT, agent TEXT, mode TEXT, page INTEGER,
                  state TEXT, process TEXT, created REAL, deadline REAL, asked REAL,
                  finished REAL, confirmed REAL, size INTEGER DEFAULT 0, recovered TEXT);
                CREATE TABLE IF NOT EXISTS children(parent TEXT, pid INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS waiting(id TEXT PRIMARY KEY, seconds REAL);
                CREATE INDEX IF NOT EXISTS created_at ON calls(created);
                CREATE INDEX IF NOT EXISTS outputs ON calls(finished) WHERE state='done';
                CREATE INDEX IF NOT EXISTS active ON calls(state,mode);
                CREATE INDEX IF NOT EXISTS pages ON calls(agent,page,confirmed);
            """)

    @contextmanager
    def write(self):
        with closing(sqlite3.connect(self.root / "calls.sqlite", timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def reserve(self, machine, call, mode, limits):
        now = self.clock()
        ident = key(machine, call["id"])
        created = call["created"]
        if created < now - 7 * DAY:
            return "unknown"
        if not now - 7 * DAY <= created <= now + 5:
            raise ValueError("Invalid creation time")
        agent = digest([machine, call["project"], call["instance"]])
        signature = digest([agent, call["words"], call["flags"], call.get("body")])
        with self.write() as db:
            old = db.execute("SELECT * FROM calls WHERE id=?", (ident,)).fetchone()
            if old:
                if old["hash"] and old["hash"] != signature:
                    raise ValueError("Call ID conflict")
                if old["state"] != "reserved":
                    return old["state"]
                deadline = old["deadline"]
            else:
                window = write_window(call) if mode == "write" else 30
                deadline = min(call["deadline"], created + (DAY if call.get("context") else window))
                if not created <= deadline:
                    raise ValueError("Invalid deadline")
                waiting = mode == "wait"
                count = db.execute("""SELECT count(*) FROM calls WHERE state IN ('reserved','running')
                                      AND (mode='wait')=?""", (waiting,)).fetchone()[0]
                if count >= limits["waits" if waiting else "commands"] or self.space(db) >= CAPACITY:
                    raise Failure("STATE_BUSY")
                db.execute("""INSERT INTO calls(id,hash,project,agent,mode,page,state,created,deadline,asked)
                              VALUES(?,?,?,?,?,?,'reserved',?,?,?)""",
                           (ident, signature, call["project"], agent, mode,
                            call["path"] in PAGES and not call["flags"]["dry_run"], created, deadline, now))
            if deadline < now:
                db.execute("UPDATE calls SET state='refused' WHERE id=?", (ident,))
                return "refused"
            return "reserved"

    def claim(self, ident):
        with self.write() as db:
            now = self.clock()
            return db.execute("""UPDATE calls SET state='running',process=? WHERE id=? AND state='reserved'
                                 AND deadline>=? RETURNING *, ?-created AS age""",
                              (claims.identity(), ident, now, now)).fetchone()

    def page(self, row, machine=None, instance=None):
        if row["page"]:
            with self.write() as db:
                alternate = row["agent"]
                if instance and not instance.get("child"):
                    alternate = digest([machine, row["project"], instance | dict(child=True)])
                saved = db.execute("""SELECT id,finished FROM calls WHERE agent IN (?,?) AND page=1 AND state='done'
                                      AND confirmed IS NULL AND finished>?
                                      AND id NOT IN (SELECT recovered FROM calls WHERE agent IN (?,?) AND recovered IS NOT NULL
                                                     AND state IN ('running','done'))
                                      ORDER BY agent=? DESC,finished LIMIT 1""",
                                   (row["agent"], alternate, self.clock()-DAY, row["agent"], alternate,
                                    row["agent"])).fetchone()
                if saved:
                    db.execute("UPDATE calls SET recovered=? WHERE id=?", (saved["id"], row["id"]))
                    return saved["finished"], read(self.results / saved["id"])

    def confirm(self, ids, db=None):
        if db is None:
            with self.write() as db:
                return self.confirm(ids, db)
        db.executemany("""WITH RECURSIVE pages(id) AS (SELECT ? UNION
                              SELECT recovered FROM calls JOIN pages USING(id) WHERE recovered IS NOT NULL)
                              UPDATE calls SET confirmed=coalesce(confirmed,?) WHERE state='done' AND id IN pages""",
                           [(ident, self.clock()) for ident in ids])

    def armed(self, ident, seconds):
        with self.write() as db:
            db.execute("INSERT OR REPLACE INTO waiting VALUES(?,?)", (ident, seconds))

    def finish(self, ident, result):
        save(self.results / ident, result)
        self.status(ident)

    def status(self, ident, *, created=None, action=None):
        now = self.clock()
        with self.write() as db:
            if created is not None:
                if not now-7*DAY <= created <= now+5:
                    return dict(state="unknown")
                # A negative answer fences even an earlier POST still in flight.
                db.execute("INSERT OR IGNORE INTO calls(id,state,created) VALUES(?,'refused',?)", (ident, created))
            row = db.execute("SELECT * FROM calls WHERE id=?", (ident,)).fetchone()
            if not row:
                return dict(state="unknown")
            state = row["state"]
            path = self.results / ident
            if state == "reserved" and (action == "resolve" or (action == "cancel" and row["mode"] != "write")
                                        or now > row["deadline"]):
                state = "refused"
            if state == "running":
                dead = ended(row["process"])
                if path.exists():
                    result = read(path)
                    state = "done"
                    size = path.stat().st_size
                    if self.space(db, size) + size > CAPACITY:
                        path.unlink()
                        state = "expired"
                        size = 0
                    db.execute("UPDATE calls SET finished=?,size=?,page=page AND ? WHERE id=?",
                               (now, size, result["exit"] == 0, ident))
                elif dead:
                    state = "cancelled" if row["mode"] != "write" and row["asked"] == 0 else "lost"
                    db.execute("UPDATE calls SET recovered=NULL WHERE id=?", (ident,))
                elif row["mode"] != "write" and (action == "cancel" or now-row["asked"] > 60):
                    self.stop(row)
                    db.execute("UPDATE calls SET asked=0 WHERE id=?", (ident,))
                elif action == "poll":
                    db.execute("UPDATE calls SET asked=? WHERE id=? AND asked!=0", (now, ident))
            if state == "running" and row["mode"] == "wait":
                if wait := db.execute("SELECT seconds FROM waiting WHERE id=?", (ident,)).fetchone():
                    return dict(state=state, timeout=wait[0])
            if state != row["state"]:
                if row["mode"] == "wait":
                    db.execute("DELETE FROM waiting WHERE id=?", (ident,))
                db.execute("UPDATE calls SET state=? WHERE id=?", (state, ident))
            if state == "done":
                if action == "ack":
                    self.confirm([ident], db)
                    return dict(state=state)
                return dict(state=state, **read(path))
            return dict(state=state)

    @staticmethod
    def stop(row):
        # A PID can be reused between the liveness check and delivery.
        try:
            pid = int(row["process"].split("/")[2])
            fd = os.pidfd_open(pid)
            try:
                if claims.identity(pid) == row["process"]:
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
            finally:
                os.close(fd)
        except OSError:
            pass

    def expire(self, db, ident):
        db.execute("UPDATE calls SET state='expired',size=0 WHERE id=?", (ident,))
        (self.results / ident).unlink(missing_ok=True)

    def space(self, db, extra=0):
        size = db.execute("SELECT coalesce(sum(size),0) FROM calls WHERE state='done'").fetchone()[0]
        if size + extra >= CAPACITY:
            for row in db.execute("""SELECT id,size FROM calls WHERE state='done' AND confirmed IS NOT NULL
                                     ORDER BY confirmed""").fetchall():
                self.expire(db, row["id"])
                size -= row["size"]
                if size + extra < CAPACITY:
                    break
        return size

    def handover(self, pids):
        parent = claims.identity()
        with self.write() as db:
            db.execute("DELETE FROM children")
            db.executemany("INSERT INTO children VALUES(?,?)", [(parent, pid) for pid in pids])

    def inherited(self):
        with closing(sqlite3.connect(self.root / "calls.sqlite")) as db:
            return {pid for pid, in db.execute("SELECT pid FROM children WHERE parent=? AND pid>0", (claims.identity(),))}

    def active(self):
        with closing(sqlite3.connect(self.root / "calls.sqlite")) as db:
            db.row_factory = sqlite3.Row
            return db.execute("SELECT * FROM calls WHERE state IN ('reserved','running')").fetchall()

    def sweep(self):
        for row in self.active():
            self.status(row["id"])
        now = self.clock()
        with self.write() as db:
            for row in db.execute("SELECT id FROM calls WHERE state='done' AND (confirmed<? OR finished<?)",
                                  (now-600, now-DAY)).fetchall():
                self.expire(db, row["id"])
            db.execute("DELETE FROM calls WHERE created<? AND state NOT IN ('reserved','running','done')", (now-30*DAY,))

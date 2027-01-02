"""One machine schedule per project. Each state batch commits independently."""

import time

from .store import Failure
from . import claims, content, mail, waits
lazy from . import backup


def due(db, settings, now):
    return db.execute(
        """SELECT 1 FROM maintenance WHERE
        (swept<=? OR backed<=?) AND NOT EXISTS
        (SELECT 1 FROM leases WHERE kind='sweep' AND boot=? AND until>?)""",
        (
            now - settings["sweep_seconds"],
            now - settings["backup_days"] * 86400,
            claims.BOOT,
            time.monotonic(),
        ),
    ).fetchone()


CLOCKS = {
    "attachment": """UPDATE files SET retired=:now WHERE id IN (SELECT id FROM files
        WHERE kind='attachment' AND retired IS NULL AND created<=:cutoff
        AND NOT EXISTS (SELECT 1 FROM obligations WHERE subject=files.subject AND rev=files.rev AND closed IS NULL)
        AND NOT EXISTS (SELECT 1 FROM sync_files WHERE file=files.id) LIMIT :limit)""",
    "closed": """DELETE FROM obligation_reasons WHERE event IN (SELECT event FROM obligations o WHERE closed_at<=:cutoff AND closed IS NOT NULL
        AND EXISTS(SELECT 1 FROM obligation_reasons r WHERE r.event=o.event) LIMIT :limit)""",
    "observation": """UPDATE observations SET observed=NULL,event=NULL WHERE rowid IN
        (SELECT o.rowid FROM observations o WHERE observed<=:cutoff AND NOT EXISTS
        (SELECT 1 FROM facts f WHERE (f.host,f.resource,f.object,f.version)=(o.host,o.resource,o.object,o.version)) LIMIT :limit)""",
    "sync": """UPDATE outbox SET intent=json_remove(intent,'$.files','$.prefix'),finished=NULL
        WHERE id IN (SELECT id FROM outbox WHERE finished<=:cutoff AND quarantine=0
        AND NOT EXISTS (SELECT 1 FROM attempts WHERE operation=outbox.id AND (quarantine OR status IN ('started','uncertain'))) LIMIT :limit)""",
    "attempt": """UPDATE attempts SET intent=json_remove(intent,'$.files','$.prefix','$.params'),finished=NULL,execution=NULL
        WHERE rowid IN (SELECT a.rowid FROM attempts a WHERE a.finished<=:cutoff AND a.quarantine=0
        AND NOT EXISTS (SELECT 1 FROM outbox o WHERE o.id=a.operation AND
         (o.quarantine OR (o.status NOT IN ('confirmed','rejected') AND o.stop IS NOT 'resolved' AND o.stop IS NOT 'expired'))) LIMIT :limit)""",
    "fence": """UPDATE executions SET route=NULL WHERE id IN (SELECT e.id FROM executions e
        WHERE route IS NOT NULL AND started<=:cutoff AND NOT EXISTS(SELECT 1 FROM seats WHERE execution=e.id)
        AND NOT EXISTS(SELECT 1 FROM attempts WHERE execution=e.id)
        AND NOT EXISTS(SELECT 1 FROM waits WHERE execution=e.id) LIMIT :limit)""",
}


class Bodies:
    """Retire the bodies of messages that closed before the cutoff.

    The search reads every file record, so it takes longer as a project grows. It runs before
    the write, and the write checks only the files that it found.
    """

    DUE = """SELECT f.id FROM files f JOIN mail m ON f.subject=m.subject AND f.rev=m.rev
        WHERE m.closed_at<=:cutoff AND f.retired IS NULL AND f.kind='body'
        AND NOT EXISTS (SELECT 1 FROM sync_files WHERE file=f.id)
        AND NOT EXISTS (SELECT 1 FROM obligations WHERE subject=m.subject AND rev=m.rev AND closed IS NULL)"""

    def __init__(self, cutoff):
        self.cutoff, self.found = cutoff, []

    def find(self, db, limit):
        self.found = [row[0] for row in db.execute(self.DUE + " LIMIT :limit", dict(cutoff=self.cutoff, limit=limit))]

    def __call__(self, tx, now, limit):
        for file in self.found[:limit]:
            tx.db.execute(f"UPDATE files SET retired=:now WHERE id IN ({self.DUE} AND f.id=:file)",
                          dict(now=now, cutoff=self.cutoff, file=file))


class Questions:
    """End the reply duty of GitHub comments from before the end of their PR or issue.

    A copy closes if the seat acknowledged it or its inbox showed it an hour ago. An unseen copy stays open as
    information. A later reopening restores neither.
    The search reads every open question, so it runs before the write, as in `Bodies`.
    """

    GRACE = 3600  # A seat can still answer a question that came just before the end.
    # The time is GitHub's. An import can be later than the end, and an edit after the end is a new question.
    # A background wait can lose its output. Only what the seat saw before its last activity counts, as in the router.
    SEEN = """(o.acknowledged IS NOT NULL OR o.shown_at<=:cutoff
        AND o.shown_at<=(SELECT last_seen FROM seats WHERE id=o.seat))"""
    DUE = f"""SELECT o.event,o.seat,o.subject,o.rev,o.acknowledged,m.topic,{SEEN} AS seen FROM obligations o CROSS JOIN messages m ON m.id=o.subject
        CROSS JOIN topics t ON t.id=m.topic CROSS JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
        WHERE o.closed IS NULL AND (o.needs_response OR {SEEN}) AND t.ended_at<=:cutoff
        AND p.visibility='import' AND p.kind='ask' AND EXISTS (
            SELECT 1 FROM facts f WHERE f.topic=t.id AND f.kind='comment' AND f.subject=o.subject
            AND NOT f.deleted AND unixepoch(f.updated)<=t.ended_at)"""

    def __init__(self, now):
        self.cutoff, self.found = now - self.GRACE, []

    def find(self, db, limit):
        self.found = [row[0] for row in db.execute(self.DUE + " LIMIT :limit", dict(cutoff=self.cutoff, limit=limit))]

    def __call__(self, tx, now, limit):
        db, ended = tx.db, set()
        for event in self.found[:limit]:
            row = db.execute(self.DUE + " AND o.event=:event", dict(cutoff=self.cutoff, event=event)).fetchone()
            if not row:
                continue
            ended.add(row["seat"])
            db.execute("DELETE FROM obligation_reasons WHERE event=? AND closure=?", (event, tx.routing.reply))
            db.execute(
                """UPDATE obligations SET needs_response=0,urgent=0,
                   closed=CASE WHEN acknowledged IS NOT NULL THEN 'ack' WHEN ? THEN 'released' END WHERE event=?""",
                (row["seen"], event),
            )
            if row["seen"] and not row["acknowledged"]:
                tx.event("inbox.closed", row["subject"], row["rev"], seat=row["seat"], topic=row["topic"],
                         cause=event, reason="released")
        for seat in ended:
            db.execute("UPDATE seats SET counter=counter+1 WHERE id=?", (seat,))
            waits.clear_if_finished(tx, seat)


def release_pins(tx, now, limit):
    db = tx.db
    # Expiry forbids dispatch. Keep only files still owned by a possible sender.
    expired = db.execute(
        """SELECT id FROM outbox WHERE stop='expired' AND
         EXISTS(SELECT 1 FROM sync_files WHERE operation=outbox.id) LIMIT ?""",
        (limit,),
    ).fetchall()
    for (op,) in expired:
        senders = db.execute(
            """SELECT sender FROM attempts WHERE operation=? AND status IN ('started','uncertain')""",
            (op,),
        )
        if all(claims.gone(sender) for (sender,) in senders):
            db.execute("DELETE FROM sync_files WHERE operation=?", (op,))


def retire(tx, now, limit, cutoff):
    db = tx.db
    rows = db.execute(
        """SELECT rowid,id FROM seats
           WHERE rowid>(SELECT retire_cursor FROM maintenance) AND retired IS NULL AND last_seen<=?
           ORDER BY rowid LIMIT ?""",
        (cutoff, limit),
    ).fetchall()
    cursor = rows[-1]["rowid"] if len(rows) == limit else 0
    db.execute("UPDATE maintenance SET retire_cursor=?", (cursor,))
    for row in rows:
        waits.retire_idle(tx, row["id"], now)
    return bool(cursor)


def batches(settings, now):
    from functools import partial

    yield mail.expire_messages, 32
    yield mail.expire_obligations, 64
    yield Questions(now), 32
    yield release_pins, 64
    yield Bodies(now - settings["acked_days"] * 86400), 64
    for key, sql in CLOCKS.items():
        cutoff = now - settings[key + "_days"] * 86400
        yield partial(compact, sql=sql, cutoff=cutoff), 64
    yield partial(retire, cutoff=now - settings["inactive_days"] * 86400), 16


def compact(tx, now, limit, *, sql, cutoff):
    tx.db.execute(sql, dict(now=now, cutoff=cutoff, limit=limit))


def batch(store, check, clock, now, limit):
    if isinstance(clock, (Bodies, Questions)):
        clock.find(store.db, limit)

    def apply(tx):
        check()
        return clock(tx, now, limit)

    for _ in range(32):
        try:
            if not store.write(apply):
                return
        except Failure as exc:
            if exc.code != "BUDGET" or limit == 1:
                raise
            limit //= 2


def sweep(store, settings, now=None):
    now = time.time() if now is None else now
    lease = store.write(
        lambda tx: claims.acquire(tx, "sweep", store.project, claims.identity(), 300)
    )
    if not lease:
        return False

    def check():
        lease.check(store.db)

    failures = []

    def mark(column):
        def update(tx):
            check()
            tx.db.execute(f"UPDATE maintenance SET {column}=?", (now,))
            if column == "swept" and failures:
                tx.event(
                    "maintenance.failed",
                    store.project,
                    failure_types=[
                        exc.code if isinstance(exc, Failure) else type(exc).__name__
                        for exc in failures
                    ],
                )

        store.write(update)

    def rotate():
        if store.db.execute(
            "SELECT 1 FROM maintenance WHERE backed<=?",
            (now - settings["backup_days"] * 86400,),
        ).fetchone():
            backup.rotate(store, settings, check)
            mark("backed")

    from aos.observe.store import prune

    def attempt(step, *args):
        check()
        try:
            step(*args)
        except Exception as exc:
            if isinstance(exc, Failure) and exc.code == "FENCED":
                raise
            failures.append(exc)

    try:
        for clock, limit in batches(settings, now):
            attempt(batch, store, check, clock, now, limit)
        attempt(content.collect, store)
        attempt(prune, store.root, settings, now)
        attempt(rotate)
        mark("swept")
        if failures:
            raise ExceptionGroup("Maintenance failures", failures)
        return True
    finally:
        store.write(lambda tx: lease.renew(tx.db, 0))

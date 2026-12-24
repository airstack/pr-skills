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
    "acked": """UPDATE files SET retired=:now WHERE id IN (
        SELECT f.id FROM mail m JOIN files f ON f.subject=m.subject AND f.rev=m.rev
        WHERE m.closed_at<=:cutoff AND f.retired IS NULL AND f.kind='body'
        AND NOT EXISTS (SELECT 1 FROM sync_files WHERE file=f.id)
        AND NOT EXISTS (SELECT 1 FROM obligations WHERE subject=m.subject AND rev=m.rev AND closed IS NULL) LIMIT :limit)""",
    "attachment": """UPDATE files SET retired=:now WHERE id IN (SELECT id FROM files
        WHERE kind='attachment' AND retired IS NULL AND created<=:cutoff
        AND NOT EXISTS (SELECT 1 FROM obligations WHERE subject=files.subject AND rev=files.rev AND closed IS NULL)
        AND NOT EXISTS (SELECT 1 FROM sync_files WHERE file=files.id) LIMIT :limit)""",
    "closed": """DELETE FROM obligation_reasons WHERE event IN (SELECT event FROM obligations o WHERE closed_at<=:cutoff AND closed IS NOT NULL
        AND EXISTS(SELECT 1 FROM obligation_reasons r WHERE r.event=o.event)
        AND NOT EXISTS(SELECT 1 FROM obligations c WHERE c.subject=o.subject AND c.rev=o.rev
                       AND c.closed IS NULL AND c.expires>:now) LIMIT :limit)""",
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
    yield release_pins, 64
    for key, sql in CLOCKS.items():
        cutoff = now - settings[key + "_days"] * 86400
        yield partial(compact, sql=sql, cutoff=cutoff), 64
    yield partial(retire, cutoff=now - settings["inactive_days"] * 86400), 16


def compact(tx, now, limit, *, sql, cutoff):
    tx.db.execute(sql, dict(now=now, cutoff=cutoff, limit=limit))


def batch(store, check, clock, now, limit):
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

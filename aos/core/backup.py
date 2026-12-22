"""Verified online generations and offline recovery, independent of history."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing

from . import content, location
from .store import Store, database_identity, uid

STATE = "state/state.sqlite"


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def references(db, project):
    identity = database_identity(db, project)
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Bad backup database")
    files = {}
    for name, checksum, size in db.execute(
        "SELECT name,digest,size FROM files WHERE retired IS NULL"
    ):
        if not re.fullmatch(
            r"messages/(bodies|attachments)/[\w-]+\.r\d+(?:\.[a-f0-9]{32})?", name
        ):
            raise ValueError("Invalid backup reference")
        files[name] = (checksum, size)
    return identity, files


def verify(bundle, project):
    inventory = json.loads((bundle / "inventory.json").read_text())
    path = bundle / STATE
    with closing(sqlite3.connect(location.sqlite_uri(path) + "?immutable=1", uri=True)) as db:
        identity, files = references(db, project)
    if inventory["identity"] != list(identity):
        raise ValueError("Backup identity changed")
    names = (
        set(files)
        | {STATE}
        | {n for n in ("config.jsonc", "machine.json") if (bundle / n).exists()}
    )
    if set(inventory["files"]) != names:
        raise ValueError("Incomplete inventory")
    for name in names:
        file = bundle / name
        if file.resolve() != file or digest(file) != inventory["files"][name]:
            raise ValueError("Corrupt backup file")
        if name in files:
            content.verify(file, *files[name])
    return inventory


def snapshot(store, destination, *, limit=None, check=lambda: None):
    stage = destination.with_name(".partial-" + uid())
    location.provision(stage, reserve=False)
    path = stage / STATE
    try:
        with (store.root / "messages/gc").open("ab") as guard:
            fcntl.flock(guard, fcntl.LOCK_SH)
            with closing(sqlite3.connect(path)) as copy:
                os.chmod(path, 0o600)
                check()
                store.db.backup(copy, pages=-1)
                check()
                identity, files = references(copy, store.project)
                if identity != store.identity:
                    raise ValueError("Backup identity changed")
            sources = {name: store.root / name for name in files}
            for file in (
                store.root / "config.jsonc",
                store.root.parent.parent / "machine.json",
            ):
                if file.is_file():
                    sources[file.name] = file
            if (
                limit
                and path.stat().st_size
                + sum(p.stat().st_size for p in sources.values())
                > limit
            ):
                raise ValueError("Backup exceeds byte budget")
            for name, source in sources.items():
                check()
                shutil.copy(source, stage / name)
        inventory = dict(
            identity=identity,
            files={name: digest(stage / name) for name in [STATE, *sources]},
        )
        manifest = stage / "inventory.json"
        manifest.write_text(json.dumps(inventory))
        manifest.chmod(0o600)
        if (
            limit
            and sum(
                (stage / n).stat().st_size
                for n in [*inventory["files"], "inventory.json"]
            )
            > limit
        ):
            raise ValueError("Inventory exceeds backup budget")
        verify(stage, store.project)
        for name in [*inventory["files"], "inventory.json"]:
            with (stage / name).open("rb") as file:
                os.fsync(file.fileno())
        for folder in (
            "messages/bodies",
            "messages/attachments",
            "messages",
            "state",
            "",
        ):
            content.sync_dir(stage / folder)
        check()
        stage.rename(destination)
        content.sync_dir(destination.parent)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def rotate(store, settings, check):
    root = store.root / "backups"
    for partial in root.glob(".partial-*"):
        check()
        shutil.rmtree(partial)
    destination = root / f"copy-{time.time_ns()}"
    snapshot(store, destination, limit=settings["backup_bytes"], check=check)
    used = 0
    copies = [
        destination,
        *sorted((p for p in root.glob("copy-*") if p != destination), reverse=True),
    ]
    for index, copy in enumerate(copies):
        used += sum(f.stat().st_size for f in copy.rglob("*") if f.is_file())
        if index and (
            index >= settings["backup_copies"] or used > settings["backup_bytes"]
        ):
            check()
            shutil.rmtree(copy)
    return destination


def restore(bundle, destination, project):
    inventory = verify(bundle, project)
    if destination.exists():
        raise ValueError("Restore needs a fresh destination")
    stage = destination.with_name(".restore-" + uid())
    location.provision(stage)
    try:
        for name, checksum in inventory["files"].items():
            shutil.copy(bundle / name, stage / name)
            if digest(stage / name) != checksum:
                raise ValueError("Restore copy changed")
        with closing(Store(stage, project)) as target:

            def quarantine(tx):
                # Allocate a separate display range even after repeated restores
                # of the same generation with an unreadable intervening store.
                tx.number = max(tx.number, time.time_ns())
                tx.db.execute("UPDATE project SET epoch=epoch+1")
                tx.db.execute("UPDATE leases SET until=0,generation=generation+1")
                tx.db.execute("DELETE FROM waits")
                tx.db.execute("DELETE FROM merge_locks WHERE dispatched=0")
                tx.db.execute("""UPDATE outbox SET quarantine=1 WHERE status NOT IN ('confirmed','rejected')
                                 AND stop IS NOT 'resolved' AND stop IS NOT 'expired'""")
                tx.db.execute("""UPDATE attempts SET quarantine=1,until=0,generation=generation+1
                                 WHERE status IN ('started','uncertain')""")

            target.write(quarantine)
        stage.rename(destination)
        content.sync_dir(destination.parent)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def reconcile(target, providers, policy, *, ledger):
    """Offline only. The stopped pre-restore ledger proves post-snapshot attempts.

    Without that ledger a queued snapshot cannot exclude a later sender.
    Missing, ambiguous or incomplete evidence leaves the operation quarantined.
    """
    from . import claims, sync
    from .store import Failure

    if (
        ledger.identity[:2] != target.identity[:2]
        or ledger.identity[2] + 1 != target.identity[2]
    ):
        raise Failure("FENCED")
    items = target.db.execute(
        "SELECT id,intent FROM outbox WHERE quarantine=1"
    ).fetchall()
    for op, intent in items:
        provider = providers.get(json.loads(intent)["provider"])
        if not provider:
            continue
        original = sync.latest(ledger.db, op)
        if not original or original.intent != intent:
            continue
        finished = claims.gone(original.sender)
        try:
            outcome = provider.inspect(original)
        except Exception:
            continue
        absent = (
            finished
            and outcome.settled
            and outcome.status == "absent"
            and original.status not in ("confirmed", "rejected")
        )
        if ledger.db.execute(
            "SELECT 1 FROM outbox WHERE id=? AND (quarantine OR stop IS NOT NULL)",
            (op,),
        ).fetchone():
            absent = False
        if outcome.status != "confirmed" and not absent:
            continue
        attempts = ledger.db.execute(
            "SELECT operation,number,generation,intent,sender,lease,started,boot FROM attempts WHERE operation=? ORDER BY number",
            (op,),
        ).fetchall()

        def settle(tx):
            db = tx.db
            db.executemany(
                """INSERT OR IGNORE INTO attempts
                (operation,number,generation,intent,sender,lease,started,boot,status,until,quarantine)
                VALUES(?,?,?,?,?,?,?,?,'uncertain',0,1)""",
                attempts,
            )
            db.execute(
                """UPDATE attempts SET status='uncertain',generation=generation+1,until=0
                         WHERE operation=? AND number=? AND status='started'""",
                (op, original.number),
            )
            current = sync.latest(db, op)
            if current.intent != intent or current.number != original.number:
                raise Failure("FENCED")
            status = sync.record(
                tx, current, outcome, policy, inspect=True, finished=finished
            )
            if status in ("absent", "confirmed"):
                db.execute("UPDATE attempts SET quarantine=0 WHERE operation=?", (op,))
                db.execute(
                    "UPDATE outbox SET quarantine=0 WHERE id=? AND stop IS NULL", (op,)
                )

        try:
            target.write(settle)
        except Failure:
            continue

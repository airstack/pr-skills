"""Explicit writer contract changes. Compatible builds need no transition."""

import fcntl
import sqlite3
from contextlib import closing

import msgspec

from .api import Refused
from .enrollment import check, inspect
from .registry import digest


def preview(db, target):
    fleet, epoch, source, rev = db.execute(
        "SELECT fleet,epoch,pin,rev FROM authority"
    ).fetchone()
    version = db.execute("SELECT revision FROM delivery_version").fetchone()[0]
    plan = {
        "fleet": fleet,
        "epoch": epoch,
        "rev": rev,
        "source": source,
        "target": target,
        "deliveries": version,
    }
    return {**plan, "digest": digest(plan)}


def require_quiescence(db):
    pause = db.execute("SELECT body FROM resource WHERE key='control/fleet'").fetchone()
    if not pause or not pause[0] or not msgspec.json.decode(pause[0]).get("active"):
        raise Refused("upgrade.pause_required")
    lease = db.execute("SELECT body FROM resource WHERE key='landing/lease'").fetchone()
    if lease and lease[0] and msgspec.json.decode(lease[0]).get("phase") != "idle":
        raise Refused("upgrade.reconcile_first")
    if db.execute("""SELECT 1 FROM resource WHERE body IS NOT NULL AND (
           key='board-state/transition'
           OR key GLOB 'freeze/*' OR key GLOB 'effects/*' OR key GLOB 'board-pending/*')
           LIMIT 1""").fetchone():
        raise Refused("upgrade.reconcile_first")


def change(root, registry, expected=None):
    """Keep the fleet and epoch. All durable obligations and retry keys survive."""
    inspect(root)
    mode = "rw" if expected else "ro"
    with (
        closing(
            sqlite3.connect(
                (root / "state.sqlite").as_uri() + "?mode=" + mode,
                uri=True,
                timeout=2,
            )
        ) as db,
        db,
    ):
        db.execute("BEGIN IMMEDIATE" if expected else "BEGIN")
        check(root, db)
        proposal = preview(db, registry.pin)
        if expected is not None and expected != proposal["digest"]:
            raise Refused("upgrade.preview_changed")
        if proposal["source"] == proposal["target"]:
            return {**proposal, "action": "unchanged"}
        require_quiescence(db)
        if expected is None:
            return {**proposal, "action": "preview"}
        with (root / "owner.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Refused("upgrade.stop_watcher") from exc
            # Keep the lock through commit so no service can adopt the old contract.
            db.execute(
                "UPDATE resource SET body=NULL,rev=? WHERE key='service/watcher' AND body IS NOT NULL",
                (proposal["rev"] + 1,),
            )
            db.execute(
                "UPDATE authority SET pin=?,rev=rev+1 WHERE singleton=1",
                (registry.pin,),
            )
            db.commit()
            return {**proposal, "action": "applied"}

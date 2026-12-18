"""Read a closed 0.8.5 snapshot without opening the old writer or its locks."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from aos.core.api import Refused

from .landing import preview


def require(condition, code):
    if not condition:
        raise Refused("migration." + code)


def unique(fields):
    result = dict(fields)
    require(len(result) == len(fields), "duplicate_field")
    return result


def fingerprint(root, *, fleet_override=None):
    require(root.is_dir() and not root.is_symlink(), "invalid_source")
    result = hashlib.sha256()
    for name in ("fleet.json", "fleet/director.md", "inbox.sqlite3"):
        path = root / name
        require(not path.is_symlink() and not path.parent.is_symlink(), "linked_source")
        if path.exists():
            require(path.is_file(), "invalid_file")
            with path.open("rb") as source:
                result.update(name.encode())
                if name == "fleet.json" and fleet_override is not None:
                    result.update(hashlib.sha256(fleet_override).digest())
                else:
                    result.update(hashlib.file_digest(source, "sha256").digest())
    for suffix in ("-wal", "-shm", "-journal"):
        path = root / ("inbox.sqlite3" + suffix)
        require(not path.exists() and not path.is_symlink(), "unclosed_inbox")
    return result.hexdigest()


def read_mail(root, data):
    path = root / "inbox.sqlite3"
    if "inbox" not in data:
        require(not path.exists(), "orphan_inbox")
        return []
    require(data["inbox"] and path.is_file(), "missing_inbox")
    # immutable=1 prevents SQLite from trying to create a journal in the source.
    with closing(
        sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        identity = (data["fleet"], data["epoch"], data["inbox"], 1)
        require(
            db.execute("SELECT * FROM identity").fetchall() == [identity],
            "inbox_mismatch",
        )
        require(
            db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
            and not db.execute("PRAGMA foreign_key_check").fetchall(),
            "inbox_corrupt",
        )
        db.row_factory = sqlite3.Row
        messages = []
        for raw in db.execute(
            "SELECT message.*,persistent FROM current LEFT JOIN message USING(id) ORDER BY current.id"
        ):
            row = dict(raw)
            require(
                row["id"] is not None
                and row["persistent"] == int(row["op"] in ("control", "keyed")),
                "invalid_current",
            )
            row["audience"] = dict(
                db.execute("SELECT seat,pending FROM audience WHERE id=?", (row["id"],))
            )
            row["receipts"] = {
                (seat, execution): bool(ack)
                for seat, execution, ack in db.execute(
                    "SELECT seat,execution,ack FROM receipt WHERE id=?", (row["id"],)
                )
            }
            messages.append(row)
        return messages


@dataclass
class Snapshot:
    root: Path
    digest: str
    fleet: dict
    mail: list
    legacy_pause: bool


def load(root):
    before = fingerprint(root)
    require((root / "fleet.json").is_file(), "missing_fleet")
    data = json.loads((root / "fleet.json").read_bytes(), object_pairs_hook=unique)
    require(
        isinstance(data, dict)
        and type(data.get("schema")) is int
        and data["schema"] == 1
        and not data.get("pending"),
        "unsupported_fleet",
    )
    require(
        all(
            isinstance(data.get(name), str) and data[name]
            for name in ("fleet", "repository", "machine", "primary")
        )
        and type(data.get("epoch")) is int
        and data["epoch"] > 0
        and isinstance(data.get("seats"), dict),
        "invalid_identity",
    )
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", data["repository"]), "invalid_repository")
    mail = read_mail(root, data)
    legacy = root / "fleet/director.md"
    paused = False
    if legacy.exists():
        header = re.split(
            r"^## (?!State$)", legacy.read_text(), maxsplit=1, flags=re.MULTILINE
        )[0]
        paused = bool(re.search(r"^paused:[ \t]*yes[ \t]*$", header, re.MULTILINE))
    require(before == fingerprint(root), "snapshot_changed")
    return Snapshot(root, before, data, mail, paused)


def report(snapshot):
    data = snapshot.fleet
    blockers = []
    pending = data.get("landing", {})
    require(isinstance(pending, dict), "landing_invalid")
    recheck = []
    reason = None
    if pending and (
        not isinstance(pending.get("queue"), list)
        or ("lease" in pending and not pending["lease"])
        or (not pending.get("queue") and pending.get("skipped"))
    ):
        blockers.append("landing.invalid")
    if pending.get("queue"):
        try:
            recheck = preview(snapshot)
        except Refused as exc:
            reason = str(exc)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            reason = "landing.incomplete_evidence"
        if not recheck:
            blockers.append("landing.queue")
    if pending.get("lease") and not recheck:
        blockers.append("landing.lease")
    if any(
        row["state"] not in ("done", "absent")
        for row in data.get("effects", {}).values()
    ):
        blockers.append("effects.pending")
    if any(
        row["status"] not in ("closed", "superseded")
        for row in data.get("decisions", {}).values()
    ):
        blockers.append("decisions.open")
    if any(row.get("frozen") for row in data.get("assignments", {}).values()):
        blockers.append("assignments.frozen")
    if any(row["status"] == "assigned" for row in data["seats"].values()):
        blockers.append("seats.unstarted")
    # A v0.8.5 queue removal does not delete its review records. Never
    # transfer an approval or classification, even for a still-open PR.
    archived = {"completed_deliveries": 0}
    queued = {str(item["pr"]) for item in recheck}
    assignments = data.get("assignments", {})
    assigned = {str(pr) for row in assignments.values() for pr in row.get("prs", [])}
    for kind in ("reviews", "classifications"):
        records = data.get(kind, {})
        require(isinstance(records, dict), "invalid_" + kind)
        archived[kind] = 0
        unresolved = False
        for key, row in records.items():
            if key in queued:
                continue  # preview validated the live row and its owner.
            if (
                not re.fullmatch("[1-9][0-9]*", key)
                or not isinstance(row, dict)
                or str(row.get("pr", key)) != key
                or key in assigned
                or row.get("owner") in assignments
                or pending.get("queue")
                and not recheck
            ):
                unresolved = True
            else:
                archived[kind] += 1
        if unresolved:
            blockers.append(kind + ".requires_reconciliation")
    for kind in ("referrals", "handoffs"):
        if data.get(kind):
            blockers.append(kind + ".requires_reconciliation")
    completed = {
        sid
        for sid, row in data["seats"].items()
        if row["status"] == "completed"
        and all(run.get("ended") for run in row["executions"])
    }
    active = {sid for sid, row in data["seats"].items() if row["status"] == "active"}
    if any(
        row["status"] == "completed"
        and any(not run.get("ended") for run in row["executions"])
        for row in data["seats"].values()
    ):
        blockers.append("seats.unfinished_execution")
    inactive = False
    for message in snapshot.mail:
        persistent = message["op"] in ("keyed", "control")
        if (
            persistent
            and message["scope"] == "seat"
            and message["target"] not in active
        ):
            inactive = True
        for sid, unread in message["audience"].items():
            if not unread or sid in active:
                continue
            if unread == 1 and sid in completed and not persistent:
                archived["completed_deliveries"] += 1
            else:
                inactive = True
    if inactive:
        blockers.append("mail.inactive_recipient")
    # State outside the two stores must have its own disposition before activation.
    leftovers = [
        name
        for name in (
            "board",
            "active-board",
            "merge-turn.json",
            "land",
            "fleet/seats",
            "watch.json",
        )
        if (snapshot.root / name).exists()
    ]
    return {
        "source_schema": 1,
        "archived": archived,
        "retired": sum(row["status"] == "completed" for row in data["seats"].values()),
        "ended_executions": sum(
            bool(run.get("ended"))
            for row in data["seats"].values()
            for run in row["executions"]
        ),
        "resolved_effects": sum(
            row["state"] in ("done", "absent")
            for row in data.get("effects", {}).values()
        ),
        "resolved_decisions": sum(
            row["status"] in ("closed", "superseded")
            for row in data.get("decisions", {}).values()
        ),
        "digest": snapshot.digest,
        "epoch": data["epoch"],
        "seats": sum(row["status"] == "active" for row in data["seats"].values()),
        "roots": len(data.get("roots", {})),
        "assignments": len(data.get("assignments", {})),
        "messages": sum(m["op"] != "control" for m in snapshot.mail),
        "controls": sum(m["op"] == "control" for m in snapshot.mail),
        "legacy_pause": snapshot.legacy_pause,
        "recheck_queued": recheck,
        "landing_blocker": reason,
        "blockers": blockers,
        "activation_blockers": [
            "offline_rehearsal_only",
            "verify_receiver_shutdown",
            "verify_writer_fences",
            *leftovers,
        ],
        "converted": False,
    }

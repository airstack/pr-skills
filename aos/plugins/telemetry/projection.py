"""Local API 1 status view. No CLI imports or writer initialization."""

import json
import os
import stat
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from aos.core.local_config import primary, settings
from aos.observe.reader import reader


class Invalid(ValueError):
    pass


def require(condition):
    if not condition:
        raise Invalid()


def gitdir(root):
    dot = root / ".git"
    if dot.is_file():
        text = dot.read_text().strip()
        require(text.startswith("gitdir: "))
        dot = (root / text[8:]).resolve()
    if not dot.is_dir():
        raise OSError("no checkout")
    pointer = dot / "commondir"
    return (
        (dot / pointer.read_text().strip()).resolve()
        if pointer.is_file()
        else dot.resolve()
    )


def checkouts(common, home):
    result = [str(home)]
    for pointer in sorted((common / "worktrees").glob("*/gitdir")):
        try:
            root = (pointer.parent / pointer.read_text().strip()).resolve().parent
            if root != home and root.is_dir() and gitdir(root) == common:
                result.append(str(root))
        except (OSError, ValueError):
            continue
    return result


def records(db, prefix):
    rows = db.execute(
        "SELECT key,body FROM resource WHERE key>=? AND key<? AND body IS NOT NULL ORDER BY key",
        (prefix + "/", prefix + "0"),
    )
    return {k[len(prefix) + 1 :]: json.loads(raw) for k, raw in rows}


def instant(ms):
    if not ms:
        return None
    require(type(ms) is int and ms > 0)
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()  # noqa: UP017 - API 1 supports Python 3.10


def execution(key, record, seat, authority):
    current = seat["execution"] == key
    route = record.get("route", "")
    kind, _, addr = route.partition(":")
    harness = record.get("harness")
    native = record.get("native")
    if not current:
        require(not record["active"])
    else:
        require(seat["active"] == record["active"])
    start, end = instant(record.get("started_ms")), instant(record.get("ended_ms"))
    require(type(record["active"]) is bool and (not record["active"] or not end))
    if start and end:
        require(record["started_ms"] <= record["ended_ms"])
    if not start or (not record["active"] and not end):
        # A receiver without an interval cannot own session activity.
        native = None
    return {
        "id": key,
        "alias": authority["primary"] or None,
        "harness": harness,
        "model": record.get("model"),
        "effort": record.get("effort"),
        "skills_version": None,
        "repository": authority["repository"],
        "worktree": None,
        "native": {
            "session": native if harness == "claude" else None,
            "codex_thread": native if harness == "codex" else None,
            "subagent": None,
        },
        "t3": {
            "thread": addr if kind == "t3" and addr else None,
            "environment": None,
            "project": None,
        },
        "started": start,
        "ended": end,
        "end_reason": None,
    }


def seats(db, authority, ended_after, coverage):
    seats = records(db, "seat")
    assignments = records(db, "assignment")
    runs = defaultdict(list)
    observed = {}
    for eid, record in records(db, "execution").items():
        sid = record["seat"]
        if record.get("migration_fence") is True:
            require(record["active"] is False and "route" not in record)
            continue
        require(sid in seats)
        if not record.get("route"):
            # A reserved successor is not yet a bound receiver.
            require(not record["active"])
            continue
        observed[eid] = sid
        item = execution(eid, record, seats[sid], authority)
        if (
            ended_after is not None
            and item["ended"]
            and record["ended_ms"] / 1000 < ended_after
        ):
            continue
        runs[sid].append(item)
        key = "native_known" if any(item["native"].values()) else "native_unknown"
        coverage[key] += 1
    result = []
    for sid, seat in seats.items():
        require(seat["seat"] == sid and observed.get(seat["execution"]) == sid)
        items = sorted(runs[sid], key=lambda row: (row["started"] or "", row["id"]))
        if ended_after is not None and not items and not seat["active"]:
            continue
        work = assignments.get(sid, {})
        pr, issue = seat.get("pr"), seat.get("issue")
        role = seat["role"]
        result.append(
            {
                "id": sid,
                "parent": seat["parent"],
                "skill": "pr-" + ("coordinator" if role == "queue" else role),
                "mode": "fleet"
                if role == "queue"
                else "board"
                if role == "coordinator"
                else "role",
                "status": "active"
                if seat["active"]
                else "lost"
                if seat.get("lost")
                else "completed",
                "created": None,
                "lane": seat.get("lane"),
                "scope": {"pr": pr, "issue": issue, "board": None},
                "prs": sorted(set(work.get("prs", [])) | ({pr} if pr else set())),
                "issues": sorted(
                    set(work.get("issues", [])) | ({issue} if issue else set())
                ),
                "executions": items,
            }
        )
    return result


def pending(home, common):
    """A verified configuration publication can leave a staged writer fence."""
    stores = [
        home / path
        for path in (".aos-pr-skills/state/fleet.json", ".aos/fleet.json")
        if os.path.lexists(home / path)
    ]
    if not stores:
        return False
    private = common / "aos-install"
    try:
        if len(stores) != 1 or os.path.lexists(private / "pending"):
            return True

        def read(path):
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size > 4096
                or path.resolve() != path
            ):
                raise ValueError
            return json.loads(path.read_bytes())

        done = private / "config-complete"
        if any(
            p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077
            for p in (private, done)
        ):
            return True
        record = read(done)
        marker = read(stores[0])
        return not (
            record == read(private / "legacy-transition")
            and record["action"] == "transition"
            and record["source"]
            and marker["source"] == record["source"]
            and marker["schema"] == 0
            and marker["pending"] is True
            and marker["cutover"] == "staged"
        )
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return True


def status(checkout, ended_after=None, *, expected=None):
    checkout = Path(checkout).resolve()
    common = gitdir(checkout)
    home = primary(common)
    require(gitdir(home) == common)
    directory = common / "aos"
    if expected is not None:
        require(expected == directory)
    cfg = settings(home, checkout)
    coverage = {
        "native_known": 0,
        "native_unknown": 0,
        "executions": "retained_only",
        "outbox": "unsupported",
        "diagnostics": "available"
        if (directory / "events.sqlite").is_file()
        else "absent",
    }
    result = {
        "api": 1,
        "mode": "shadow" if cfg.get("AOS_TELEMETRY") == "shadow" else "off",
        "machine": cfg.get("AOS_MACHINE_ALIAS") or None,
        "pins": {
            "fleet": cfg.get("AOS_FLEET_ID") or None,
            "repository": cfg.get("AOS_REPOSITORY") or None,
        },
        "checkout": {
            "current": str(checkout),
            "primary": str(home),
            "worktrees": checkouts(common, home),
        },
        "fleet": None,
        "outbox": False,
        "seats": [],
        "coverage": coverage,
    }
    if not directory.exists() and not directory.is_symlink():
        if pending(home, common):
            raise Pending()
        return result
    marker = directory / "managed"
    if not directory.is_symlink() and not marker.exists() and not marker.is_symlink():
        if pending(home, common):
            raise Pending()
        # A scoped trace store is independent of API 1 enrollment.
        if (directory / "state.sqlite").exists():
            from aos.observe.files import STATE_ID

            with reader(directory / "state.sqlite") as db:
                require(db.execute("PRAGMA application_id").fetchone()[0] == STATE_ID)
            coverage["diagnostics"] = "unsupported"
            return result
        with reader(directory / "events.sqlite") as db:
            require(
                db.execute("SELECT 1 FROM meta WHERE k='schema' AND v='1'").fetchone()
            )
            require(
                db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='traces' AND type='table'"
                ).fetchone()
            )
        coverage["diagnostics"] = "unsupported"
        return result
    require(not directory.is_symlink() and not marker.is_symlink() and marker.is_file())
    fleet = marker.read_text().strip()
    with reader(directory / "state.sqlite") as db:
        rows = db.execute("SELECT * FROM authority CROSS JOIN enrollment").fetchall()
        require(len(rows) == 1)
        row = dict(rows[0])
        require(
            row["format"] == 1
            and row["location"] == str(directory)
            and row["fleet"] == str(UUID(fleet))
            and row["epoch"] >= 1
        )
        result["fleet"] = {
            "id": fleet,
            "repository": row["repo"],
            "epoch": row["epoch"],
            "primary": row.get("primary_alias") or "",
        }
        if not result["fleet"]["primary"]:
            coverage["primary_alias"] = "unknown"
        result["seats"] = seats(db, result["fleet"], ended_after, coverage)
    return result


class Pending(Exception):
    pass

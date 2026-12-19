"""Read one bounded store snapshot at a time. No CLI runtime or forge imports."""

import json
import os
import re
import sqlite3
import stat
import time
from pathlib import Path

from aos.core.local_config import primary, settings
from aos.observe.files import STATE_ID, validate
from aos.observe.reader import reader

from .adapter import dump
from .projection import Pending, checkouts, gitdir, require

# No message bodies, claim tokens, arbitrary payloads or authentication data.
_STATE = {
    1: (
        "observations",
        "subject,observed,CASE WHEN subject='report/v1' THEN payload END AS payload",
    ),
    2: ("refreshes", "subject,expires"),
    3: ("revisions", "sha"),
    4: ("timers", "subject,name,stamp"),
    5: ("deliveries", "scope,remind"),
    6: ("receipts", "attempt,payload"),
    7: ("routing", "subject"),
    8: ("mail", "priority"),
}
_EVENTS = {1: "traces", 2: "spans", 3: "events", 4: "trace_work", 5: "log_refs"}
_ERRORS = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, OverflowError)


def _row(db, store, entity, key):
    if store == "events":
        from .event_rows import snapshot

        return snapshot(db, entity, key)
    table, fields = _STATE[entity]
    column = "seq" if entity == 8 else "id"
    row = db.execute(
        f"SELECT {column} AS id,repo,{fields} FROM {table} WHERE {column}=?", (key,)
    ).fetchone()
    if not row:
        return None
    item = {"kind": table, **dict(row)}
    raw = item.pop("payload", None)
    if table != "receipts" and not (
        table == "observations" and item["subject"] == "report/v1"
    ):
        return item
    try:
        payload = json.loads(raw)
        require(isinstance(payload, dict))
        if table == "receipts":
            item["active"] = bool(payload)
            if type(payload.get("pr")) is int:
                item["pr"] = payload["pr"]
        else:
            require(isinstance(payload.get("rows"), list))
            item["prs"] = [_pull(pr) for pr in payload["rows"]]
            item["complete"] = payload.get("complete") is True
    except (TypeError, ValueError, RecursionError):
        # Preserve the key and advance the cursor. Never interpret corrupt
        # private data as a cleared receipt or a complete observation.
        item["coverage"] = "unavailable"

    return item


def _pull(pr):
    # The report cache also contains conversations, issue text and private
    # decisions. Only expose typed measurements for the companion.
    require(isinstance(pr, dict) and type(pr.get("pr")) is int)
    result = {"pr": pr["pr"]}
    for name in ("complete", "signoff", "draft", "conflict"):
        if type(pr.get(name)) is bool:
            result[name] = pr[name]
    for name in ("head", "base"):
        if isinstance(pr.get(name), str) and re.fullmatch(r"[0-9a-f]{40,64}", pr[name]):
            result[name] = pr[name]
    if pr.get("tests") in (
        "passed",
        "pending",
        "failed",
        "unknown",
        "missing",
        "skipped",
    ):
        result["tests"] = pr["tests"]
    require(isinstance(pr.get("issues", []), list))
    result["issues"] = [n for n in pr.get("issues", []) if type(n) is int and n > 0]
    return result


def _metadata(db, store):
    meta = dict(db.execute("SELECT k,v FROM meta"))
    require(meta["schema"] == "1")
    require(
        len(bytes.fromhex(meta["source"])) == 16
        and len(bytes.fromhex(meta["generation"])) == 4
    )
    if store == "state":
        require(db.execute("PRAGMA application_id").fetchone()[0] == STATE_ID)
        require(db.execute("PRAGMA user_version").fetchone()[0] == 1)
    else:
        require(
            db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='traces'"
            ).fetchone()
        )
    floor = int(meta["floor"])
    high, latest = db.execute(
        "SELECT seq,at_us FROM changes ORDER BY seq DESC LIMIT 1"
    ).fetchone() or (floor, None)
    return {
        "store": store,
        "source": meta["source"],
        "generation": meta["generation"],
        "floor": floor,
        "high_water": high,
        "latest_us": latest,
        "observed_us": time.time_ns() // 1000,
        "lost_records": int(meta.get("lost_records", 0)),
        "coverage": "local",
    }


def _scan(db, store, entity, key, limit):
    # Resume by stable key. Concurrent changes replay after the original watermark.
    tables = _STATE if store == "state" else _EVENTS
    require(entity in tables)
    for kind in range(entity, len(tables) + 1):
        table = tables[kind] if store == "events" else tables[kind][0]
        column = {"trace_work": "trace_key", "mail": "seq"}.get(table, "id")
        for row in db.execute(
            f"SELECT DISTINCT {column} FROM {table} WHERE {column}>? ORDER BY 1 LIMIT ?",
            (key if kind == entity else 0, limit),
        ):
            yield None, kind, row[0], 1, None


def _page(db, meta, args):
    high = meta["high_water"]
    through = args.through if args.through is not None else high
    identity = meta["source"], meta["generation"]
    result = {"api": 2, **meta}
    if (
        (args.source, args.generation) != identity
        or through > high
        or through < meta["floor"]
        or (not args.scan and args.after > through)
        or (not args.scan and args.after < meta["floor"])
    ):
        return 2, {**result, "error": "resync_required", "coverage": "partial"}
    if args.scan:
        rows = _scan(db, args.command, args.scan, args.after, args.limit + 1)
    else:
        rows = db.execute(
            "SELECT seq,entity,entity_key,change,at_us FROM changes WHERE seq>? AND seq<=? ORDER BY seq LIMIT ?",
            (args.after, through, args.limit + 1),
        )
    result.update(
        through=through, after=args.after, scan=args.scan, has_more=False, rows=[]
    )
    # Reserve space for cursor growth and the final newline.
    remaining = args.max_bytes - len(dump(result)) - 24
    for seq, entity, key, change, at in rows:
        require(
            change in (1, 2)
            and entity in (_STATE if args.command == "state" else _EVENTS)
        )
        if len(result["rows"]) == args.limit:
            result["has_more"] = True
            break
        value = _row(db, args.command, entity, key) if change == 1 else None
        item = {
            "seq": seq,
            "entity": entity,
            "key": key,
            "at_us": at,
            "deleted": value is None,
            "value": value,
        }
        remaining -= len(dump(item)) + 1
        if remaining < 0:
            if not result["rows"]:
                return 2, {"api": 2, "error": "row_too_large"}
            result["has_more"] = True
            break
        result["rows"].append(item)
        result["after"] = key if args.scan else seq
        if args.scan:
            result["scan"] = entity
    if len(dump(result)) + 1 > args.max_bytes:
        return 2, {"api": 2, "error": "row_too_large"}
    return 0, result


def read_store(directory, store, args):
    require(store in ("state", "events"))
    info = directory.lstat()
    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
    )
    path = directory / (store + ".sqlite")
    validate(path)
    with reader(path) as db:
        meta = _metadata(db, store)
        return _page(db, meta, args) if args else meta


def respond(args):
    checkout = Path.cwd().resolve()
    common = gitdir(checkout)
    home = primary(common)
    require(gitdir(home) == common)
    directory = common / "aos"
    if any(
        (home / old).exists()
        for old in (".aos-pr-skills/state/fleet.json", ".aos/fleet.json")
    ):
        raise Pending()
    if os.path.lexists(directory / "managed"):
        return 2, {"api": 2, "error": "managed_store"}
    if args.command != "status":
        return read_store(directory, args.command, args)
    cfg = settings(home, checkout)
    result = {
        "api": 2,
        "capabilities": ["events", "state", "scan"],
        "mode": "shadow" if cfg.get("AOS_TELEMETRY") == "shadow" else "off",
        "checkout": {
            "primary": str(home),
            "current": str(checkout),
            "worktrees": checkouts(common, home),
        },
        "stores": {},
        "correlation": "best_effort",
    }
    for store in ("events", "state"):
        try:
            result["stores"][store] = read_store(directory, store, None)
        except _ERRORS:
            result["stores"][store] = {
                "coverage": "unavailable",
                "observed_us": time.time_ns() // 1000,
            }
    return 0, result

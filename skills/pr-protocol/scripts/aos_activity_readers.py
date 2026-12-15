"""Durable seat pages and retention under the activity transaction (#104)."""

import json
import time

import aos_activity as log
import aos_state as state


def scope(seat):
    if seat["skill"] == "pr-director":
        return "fleet"
    if seat["skill"] != "pr-coordinator":
        raise state.Refused("activity reader requires director or coordinator")
    if seat.get("lane"):
        return "lane:" + seat["lane"]
    return "own"


def visible(event, seat, view, data):
    if view == "fleet":
        return True
    if view == "own":
        # Only this coordinator and its own descendants. Never join on PR number alone.
        actor = event["seat"]
        seen = set()
        while actor and actor not in seen:
            if actor == seat["id"]:
                return True
            seen.add(actor)
            actor = data["seats"].get(actor, {}).get("parent")
        return False
    lane = seat["lane"]
    return event.get("turn_lane", event.get("target_lane", event["lane"])) in (lane, "all")


def consume(db, data, seat, run, args):
    sid, execution, view = seat["id"], run["id"], scope(seat)
    m = log.metadata(db)
    row = db.execute("SELECT * FROM readers WHERE seat=? AND scope=?", (sid, view)).fetchone()
    if args.cmd == "ack":
        if (
            not row
            or row["mark"] != args.mark
            or row["execution"] != execution
            or not m["floor"] <= row["cursor"] < row["through"] <= m["high"]
        ):
            raise state.Refused("invalid or expired page mark")
        updated = db.execute(
            """UPDATE readers SET cursor=through,acknowledged=?,mark=NULL,execution=NULL,through=NULL
                            WHERE seat=? AND scope=? AND cursor=? AND mark=? AND execution=?""",
            (time.time(), sid, view, row["cursor"], args.mark, execution),
        )
        if updated.rowcount != 1:
            raise state.Refused("page advanced")
        return dict(cursor=row["through"])
    if not row:
        db.execute("INSERT INTO readers(seat,scope,cursor) VALUES(?,?,?)", (sid, view, m["floor"]))
    cursor = row["cursor"] if row else m["floor"]
    if not m["floor"] <= cursor <= m["high"]:
        raise ValueError("invalid reader")
    through = cursor
    events = []
    for entry in db.execute("SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT 500", (cursor,)):
        if entry["seq"] != through + 1:
            raise ValueError("missing activity row")
        through = entry["seq"]
        event = log.decode(entry)
        if visible(event, seat, view, data):
            events.append(event)
            if len(events) >= args.limit:
                break
    mark = None
    if through > cursor:
        mark = state.key("page")
        if row and row["through"] == through and row["execution"] == execution:
            mark = row["mark"]
        db.execute(
            "UPDATE readers SET execution=?,through=?,mark=? WHERE seat=? AND scope=?",
            (execution, through, mark, sid, view),
        )
    elif cursor != m["high"]:
        raise ValueError("missing activity tail")
    return dict(
        reader=sid,
        scope=view,
        first=row is None,
        cursor=cursor,
        through=through,
        more=through < m["high"],
        events=events,
        mark=mark,
    )


def backlog(db, offset=0):
    m = log.metadata(db)
    rows = db.execute(
        """SELECT seat,scope,cursor,acknowledged,? - cursor AS lag
                       FROM readers ORDER BY cursor,seat,scope LIMIT 51 OFFSET ?""",
        (m["high"], offset),
    ).fetchall()
    return dict(readers=[dict(r) for r in rows[:50]], nextReaderOffset=offset + 50 if len(rows) > 50 else None)


def retire(db, args):
    if not args.confirm_handoff or args.generation != log.metadata(db)["generation"]:
        raise state.Refused("confirm handoff and generation")
    deleted = db.execute(
        "DELETE FROM readers WHERE seat=? AND scope=? AND cursor=?", (args.seat, args.scope, args.cursor)
    )
    if deleted.rowcount != 1:
        raise state.Refused("reader changed or unknown")
    return dict(retired=args.seat, scope=args.scope)


def prune(db, args):
    m = log.metadata(db)
    limit = m["high"]
    why = "end"
    reader = db.execute("SELECT seat,scope,cursor FROM readers ORDER BY cursor,seat,scope LIMIT 1").fetchone()
    blocker = None
    if db.execute(
        "SELECT 1 FROM readers WHERE cursor IS NULL OR cursor<? OR cursor>? LIMIT 1", (m["floor"], m["high"])
    ).fetchone():
        raise ValueError("invalid reader position")
    if reader and reader["cursor"] < limit:
        limit = reader["cursor"]
        blocker = dict(reader)
        why = "reader"
    if args.apply:
        if args.generation != m["generation"] or args.through is None or not m["floor"] < args.through <= limit:
            raise state.Refused("preview again and confirm generation and eligible through sequence")
        limit = args.through
    elif args.through is not None or args.generation is not None:
        raise state.Refused("confirmation requires --apply")
    cutoff = time.time() - args.days * 86400
    through = m["floor"]
    for entry in db.execute("SELECT * FROM events WHERE seq<=? ORDER BY seq LIMIT 1000", (limit,)):
        if entry["seq"] != through + 1:
            raise ValueError("noncontiguous activity")
        if log.decode(entry)["at"] >= cutoff:
            why = "age"
            break
        through = entry["seq"]
    if through < limit and why != "age":
        why = "batch"
    count = through - m["floor"]
    if args.apply:
        if through != args.through:
            raise state.Refused("retention limit changed")
        if db.execute("DELETE FROM events WHERE seq<=?", (through,)).rowcount != count:
            raise ValueError("retention count mismatch")
        db.execute("UPDATE meta SET floor=?", (through,))
    return dict(
        applied=args.apply, through=through, count=count, limit=why, blocker=blocker if why == "reader" else None
    )


def compact(result):
    print(
        f"ACTIVITY|{result['cursor']}..{result['through']}|high={result['high']}|floor={result['floor']}"
        f"|gaps={result['gaps']}|health={result['health']}|more={int(result['more'])}|new={int(result['first'])}"
    )
    for event in result["events"]:
        print(
            json.dumps(
                {
                    k: v
                    for k, v in event.items()
                    if v is not None and k not in {"schema", "id", "execution", "source", "time"}
                },
                separators=(",", ":"),
            )
        )
    if result["mark"]:
        print("MARK|" + result["mark"])

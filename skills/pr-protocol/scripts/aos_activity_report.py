"""Read-only fleet reports. All windows are local to one generation and one SQLite snapshot."""

import hashlib
import json
import math
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime

from aos_activity import KINDS, decode, metadata, token
from aos_state import Refused

EXPORT_SCAN = 4096
SUMMARY_SCAN = 10000
SUMMARY_LANES = 100


def add_commands(subparsers):
    for name in ("export", "summary"):
        p = subparsers.add_parser(name, allow_abbrev=False)
        p.add_argument("--after", type=int, default=0, help="exclusive sequence")
        p.add_argument("--through", type=int, help="inclusive sequence")
        p.add_argument("--since", help="inclusive timestamp with UTC offset")
        p.add_argument("--until", help="exclusive timestamp with UTC offset")
        p.add_argument("--kind", choices=sorted(KINDS))
        p.add_argument("--lane")
        p.add_argument("--seat")
        p.add_argument("--pr", type=int)
        p.add_argument("--issue", type=int)
        if name == "export":
            p.add_argument("--limit", type=int, default=100, help="1 to 500 events")
            p.add_argument("--cursor", help="repeat the previous filters with its next token")


def timestamp(value):
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if dt.tzinfo is not None:
            return dt.timestamp()
    except (OSError, OverflowError, ValueError):
        pass
    raise Refused("expected ISO timestamp with UTC offset")


def filters(args):
    if not 0 <= args.after < 2**63 or (args.through is not None and not args.after <= args.through < 2**63):
        raise Refused("invalid sequence window")
    if any(n is not None and not 0 < n < 2**63 for n in (args.pr, args.issue)):
        raise Refused("expected positive work number")
    if any(v is not None and not token(v) for v in (args.seat, args.lane)):
        raise Refused("invalid seat or lane")
    since, until = timestamp(args.since), timestamp(args.until)
    if since is not None and until is not None and since >= until:
        raise Refused("empty or reversed time window")
    return dict(
        after=args.after,
        through=args.through,
        since=since,
        until=until,
        lane=args.lane,
        seat=args.seat,
        kind=args.kind,
        pr=args.pr,
        issue=args.issue,
    )


def lane(event):
    # A supervisor can free a different lane's turn. Seat still filters on the actor.
    return event.get("turn_lane") or event.get("target_lane") or event.get("lane") or ""


def matches(event, query):
    if query["since"] is not None and event["at"] < query["since"]:
        return False
    if query["until"] is not None and event["at"] >= query["until"]:
        return False
    if query["lane"] is not None and lane(event) != query["lane"]:
        return False
    for field in ("kind", "seat", "issue"):
        if query[field] is not None and event.get(field) != query[field]:
            return False
    pr = query["pr"]
    return pr is None or pr == event.get("pr") or pr in (event.get("prs") or ())


def cursor_for(meta, query, high, after):
    # A consistency check for a public query, never an authorization or a reader mark.
    data = [meta["generation"], meta["floor"], query, high, after]
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return f"{high}.{after}.{digest}"


def resume(cursor, meta, query):
    if re.fullmatch(r"[0-9]{1,19}\.[0-9]{1,19}\.[0-9a-f]{64}", cursor):
        high, after = map(int, cursor.split(".")[:2])
        if max(query["after"], meta["floor"]) < after < high <= meta["high"] and cursor == cursor_for(
            meta, query, high, after
        ):
            return high, after
    raise Refused("invalidated export cursor or changed filters")


def durations(groups, start, end):
    """Only one observed, ordered start and one explicit finish constitute a measured interval."""
    seconds = []
    for events in groups.values():
        if len(events) != 2:
            continue
        (first, begin), (last, finish) = events
        if first == start and last == end and finish >= begin:
            seconds.append(finish - begin)
    seconds.sort()
    n = len(seconds)
    return dict(
        samples=n,
        incomplete=len(groups) - n,
        totalSeconds=sum(seconds) if n else None,
        meanSeconds=statistics.mean(seconds) if n else None,
        medianSeconds=statistics.median(seconds) if n else None,
        p95Seconds=seconds[math.ceil(n * 0.95) - 1] if n else None,
    )


def summarize(events):
    counts = Counter()
    seats = set()
    lanes = defaultdict(Counter)
    progress = {}
    executions = defaultdict(list)
    turns = defaultdict(list)
    now = time.time()
    for event in events:
        kind, at, name = event["kind"], event["at"], lane(event)
        counts[kind] += 1
        lanes[name][kind] += 1
        if event.get("seat"):
            seats.add(event["seat"])
        if kind == "progress":
            progress[name] = dict(
                seat=event["seat"],
                at=at,
                seq=event["seq"],
                status=event["status"],
                ageSeconds=int(now - at) if now >= at else None,
                pr=event.get("pr"),
                issue=event.get("issue"),
            )
        elif kind in ("started", "ended"):
            executions[event["seat"], event["execution"]].append((kind, at))
        elif kind.startswith("turn-"):
            # Missing IDs on turns from before capture cannot be joined to any other event.
            turns[event.get("turn") or event["seq"]].append((kind, at))
    names = sorted(lanes)[:SUMMARY_LANES]
    return dict(
        counts=dict(counts),
        lanes={k: dict(lanes[k]) for k in names},
        laneCount=len(lanes),
        lanesTruncated=len(names) < len(lanes),
        reportingSeats=len(seats),
        latestProgress={k: progress[k] for k in names if k in progress},
        durations=dict(
            executions=durations(executions, "started", "ended"),
            turns=durations(turns, "turn-acquired", "turn-released"),
        ),
        transportSends=None,
        savedWakes=None,
    )


def scan(db, after, end, query, observed):
    """Require a contiguous retained prefix. Never turn a lost row into a valid empty page."""
    seq = after
    for row in db.execute("SELECT * FROM events WHERE seq > ? AND seq <= ? ORDER BY seq", (after, end)):
        seq += 1
        if row["seq"] != seq:
            raise ValueError("missing activity row")
        event = decode(row)
        if matches(event, query):
            if not observed["count"]:
                observed.update(first=seq, earliest=event["at"], latest=event["at"])
            observed["count"] += 1
            observed["last"] = seq
            observed["earliest"] = min(observed["earliest"], event["at"])
            observed["latest"] = max(observed["latest"], event["at"])
            yield event
    if seq < end:
        raise ValueError("missing activity row")


def report(db, args):
    """Scan a bounded range, even when no record matches. Sparse exports can have empty pages."""
    query = filters(args)
    meta = metadata(db)
    high = meta["high"]
    after = max(meta["floor"], query["after"])
    if args.cmd == "export":
        if not 1 <= args.limit <= 500:
            raise Refused("export limit must be 1 to 500")
        if args.cursor is not None:
            high, after = resume(args.cursor, meta, query)
    through = min(high, query["through"]) if query["through"] is not None else high
    previous = None
    if args.cmd == "summary" and through - after > SUMMARY_SCAN:
        previous = after = through - SUMMARY_SCAN
    end = min(through, after + EXPORT_SCAN) if args.cmd == "export" else through
    observed = dict(count=0, first=None, last=None, earliest=None, latest=None)
    events = scan(db, after, end, query, observed)
    if args.cmd == "export":
        page = []
        for event in events:
            page.append(event)
            if len(page) == args.limit:
                end = event["seq"]
                break
        details = dict(events=page, next=cursor_for(meta, query, high, end) if end < through else None)
    else:
        details = dict(previousThrough=previous, **summarize(events))
    return dict(
        high=high,
        requested=query,
        pruned=query["after"] < meta["floor"],
        window=dict(after=after, through=end) if after <= end else None,
        observed=observed,
        **details,
    )

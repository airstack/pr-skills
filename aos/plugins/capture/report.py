"""Offline check of a single fleet's stopped 0.8.5 capture. No live inputs by default."""

from collections import Counter

from aos.plugins import Directive

from .reader import parse_change


def summarize(rows):
    directives = {}
    reviews = {}
    starts, ends = set(), set()
    counts = Counter()
    for row in rows:
        if not isinstance(row, dict) or row.get("schema") != 1:
            counts["unreadable_or_unsupported"] += 1
            continue
        lost = row.get("lost")
        if type(lost) is int and lost >= 0:
            counts["reported_drops"] += lost
        key = row.get("id")
        if row.get("kind") in ("start", "end"):
            if not isinstance(key, str) or not key:
                counts["missing_call_ids"] += 1
            elif row["kind"] == "start":
                starts.add(key)
            elif type(row.get("exit")) is int:
                ends.add(key)
            continue
        if row.get("kind") != "change":
            counts["unknown_kind"] += 1
            continue
        signal = parse_change(row)
        if signal is None:
            continue
        if isinstance(signal, str):
            counts[signal] += 1
            continue
        group = directives if isinstance(signal, Directive) else reviews
        identity = signal.key()

        if identity in group:
            if group[identity] == signal:
                counts["duplicate_records"] += 1
            else:
                counts["conflicting_records"] += 1
                group[identity] = None
        else:
            group[identity] = signal
    return {
        "calls": len(starts),
        "calls_without_known_exit": len(starts - ends),
        "orphan_known_exits": len(ends - starts),
        "directive_candidates": sum(v is not None for v in directives.values()),
        "distinct_lane_targets": len(
            {d.lane for d in directives.values() if d is not None}
        ),
        "new_attestation_candidates": sum(v is not None for v in reviews.values()),
        "diagnostics": dict(counts),
    }

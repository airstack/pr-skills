"""Aggregate capture metadata. Never export call, seat or machine IDs."""

from collections import Counter, defaultdict
from math import ceil


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return {"n": 0}
    return {
        "n": len(ordered),
        "p50": ordered[ceil(len(ordered) * 0.5) - 1],
        "p95": ordered[ceil(len(ordered) * 0.95) - 1],
        "max": ordered[-1],
    }


def number(value):
    return type(value) is int and 0 <= value < 2**63


def label(value):
    return value if isinstance(value, str) and 0 < len(value) <= 64 else "unknown"


def route_name(start):
    return "/".join(
        [
            ("child" if start.get("parent") else "root"),
            *(label(start.get(k)) for k in ("entry", "route", "op")),
        ]
    )


def fleet_writes(writes, starts):
    """Join after reading all starts. Attribute only to the immediate writer."""
    groups = defaultdict(list)
    for row in writes:
        key = row.get("id")
        start = starts.get(key) if isinstance(key, str) else None
        groups[route_name(start) if start else "unattributed"].append(row)
    result = {}
    for route, group in groups.items():
        sizes = [r["bytes"] for r in group if number(r.get("bytes"))]
        result[route] = {
            "writes": len(group),
            "writing_calls": len({r["id"] for r in group})
            if route != "unattributed"
            else None,
            "bytes": sum(sizes),
            "missing_sizes": len(group) - len(sizes),
            "equal_summaries": sum(
                isinstance(r.get("before"), dict) and r["before"] == r.get("after")
                for r in group
            ),
        }
    return result


class Coverage:
    """Aggregate one population of calls without retaining identifiers."""

    def __init__(self):
        self.exits = Counter()
        self.routes = Counter()
        self.missing = Counter()
        self.timings = defaultdict(list)

    def record(self, route, end):
        self.routes[route] += 1
        self.exits[str(end.get("exit", "unknown"))] += 1
        if not end:
            self.missing[route] += 1
        if number(end.get("duration_ns")):
            self.timings[route].append(end["duration_ns"])

    def report(self, writes, starts):
        return {
            "calls": self.routes.total(),
            "exits": dict(self.exits),
            "routes": {
                route: {
                    "calls": count,
                    "unknown_exits": self.missing[route],
                    "duration_ns": distribution(self.timings[route]),
                }
                for route, count in self.routes.items()
            },
            "fleet_writes_by_route": fleet_writes(writes, starts),
        }


def profile(rows):
    starts, ends = {}, {}
    changes = Counter()
    writes = []
    unlinked = partial = 0
    sizes = defaultdict(list)
    locks = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or row.get("schema") != 1:
            continue
        key = row.get("id")
        if row.get("kind") == "change":
            source = label(row.get("source"))
            changes[source] += 1
            if source == "fleet":
                writes.append(row)
            partial += int(row.get("partial") is True)
            unlinked += int(not key)
            if number(row.get("bytes")):
                sizes[source].append(row["bytes"])
            timing = row.get("locks")
            if isinstance(timing, dict):
                for name, sample in timing.items():
                    if not isinstance(sample, dict):
                        continue
                    for field in ("wait_ns", "hold_ns"):
                        if number(sample.get(field)):
                            locks[f"{source}/{name}/{field}"].append(sample[field])
        elif isinstance(key, str) and key:
            if row.get("kind") == "start":
                starts.setdefault(key, row)
            elif row.get("kind") == "end" and type(row.get("exit")) is int:
                ends.setdefault(key, row)
    total = Coverage()
    groups = defaultdict(Coverage)
    versions = Counter()
    for key, start in starts.items():
        route = route_name(start)
        end = ends.get(key, {})
        total.record(route, end)
        groups[label(start.get("harness"))].record(route, end)
        versions[label(start.get("version"))] += 1

    # Never infer the child's harness from the parent or count an orphan twice.
    attributed = defaultdict(list)
    for row in writes:
        key = row.get("id")
        if isinstance(key, str) and key in starts:
            attributed[label(starts[key].get("harness"))].append(row)
    return {
        "calls_by_route": dict(total.routes),
        "fleet_writes_by_route": fleet_writes(writes, starts),
        "harnesses": {k: g.routes.total() for k, g in groups.items()},
        "by_harness": {k: g.report(attributed[k], starts) for k, g in groups.items()},
        "versions": dict(versions),
        "exits": dict(total.exits),
        "duration_ns": {k: distribution(v) for k, v in total.timings.items()},
        "change_rows": dict(changes),
        "partial_rows": partial,
        "changes_without_id": unlinked,
        "bytes_by_source": {
            k: {"total": sum(v), **distribution(v)} for k, v in sizes.items()
        },
        "lock_samples_ns": {k: distribution(v) for k, v in locks.items()},
    }

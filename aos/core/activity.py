"""Summarize one bounded historical window without reading seat or transcript state."""

from collections import Counter, defaultdict


def summary(log, since_ms, after=None, *, budget=50000):
    counts = Counter()
    codes = defaultdict(Counter)
    latencies = defaultdict(list)
    gaps = Counter()
    scanned = 0
    while True:
        page = log.read(after, min(1000, budget - scanned))
        for gap in page["gaps"]:
            if gap["at_ms"] >= since_ms:
                gaps[gap["kind"]] += gap["count"]
        for row in page["events"]:
            if row["at_ms"] < since_ms:
                continue
            kind = row["type"]
            counts[kind] += 1
            if kind not in ("cli.completed", "operation.completed"):
                continue
            data = row["data"]
            group = kind.split(".")[0] + "/" + str(data.get("op", "unknown"))
            codes[group][str(data.get("code", "unknown"))] += 1
            value = data.get("elapsed_us")
            if type(value) is int and value >= 0:
                latencies[group].append(value)
        scanned += len(page["events"])
        after = page["cursor"]
        if not page["more"] or scanned >= budget:
            break
    calls = {}
    for group, outcomes in sorted(codes.items()):
        durations = sorted(latencies[group])
        calls[group] = {
            "count": outcomes.total(),
            "codes": dict(outcomes),
            "timed": len(durations),
            "p95_us": durations[(95 * len(durations) - 1) // 100]
            if durations
            else None,
        }
    return {
        "aos": 1,
        "since_ms": since_ms,
        "scanned": scanned,
        "cursor": after,
        "more": page["more"],
        "gaps": dict(gaps),
        "events": dict(counts),
        "calls": calls,
    }

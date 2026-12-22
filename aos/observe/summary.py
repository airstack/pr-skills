"""Bounded, read-only command summaries. Aggregate exact samples before folding."""

import json
import math
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime

from .reader import open_history

MAX_BYTES = 64 << 20
MAX_LINES = 300_000


def stamp(value, width=16):
    return datetime.fromtimestamp(value, UTC).isoformat()[:width]


def coverage(root, runtime, since, until):
    levels = dict(runtime=runtime["log"]["level"], roles={
        name: role["log"]["level"] for name, role in runtime["roles"].items()
        if "level" in role.get("log", {})})
    debug = all(v in ("debug", "trace") for v in [levels["runtime"], *levels["roles"].values()])
    history = dict(oldest=None, losses=Counter())
    try:
        with open_history(root) as db:
            history["oldest"], = db.execute("SELECT min(recorded) FROM events").fetchone()
    except (OSError, sqlite3.Error, ValueError):
        history["unavailable"] = True
    result = dict(levels=levels, debug=debug, losses=Counter(), losses_untimed=0, malformed=0,
                  scanned=dict(rows=0, bytes=0), truncated=False, history=history, log_gap=None)
    try:
        with (root / "events/losses").open() as stream:
            for line in stream:
                try:
                    count, reason, *times = line.split()
                    if not times:
                        result["losses_untimed"] += 1
                    elif since <= float(times[0]) < until:
                        dest = result if reason.startswith("log_") else history
                        dest["losses"][reason] += int(count)
                except ValueError:
                    continue
    except OSError:
        pass
    return result


def scan(folder, window, info):
    since, until = window["since"], window["until"]
    if folder.is_symlink():
        return
    try:
        info["log_gap"] = (folder / "gap").stat().st_mtime
    except OSError:
        pass
    files = []
    for path in folder.glob("commands-*.jsonl"):
        if not path.is_symlink() and path.is_file():
            try:
                files.append((int(path.stem.removeprefix("commands-")) * 3600, path))
            except ValueError:
                continue
    window["covered_from"] = max(since, info["log_gap"] or since, min(files)[0] if files else since)
    window["clipped"] = window["covered_from"] > since
    scanned = info["scanned"]
    decode = json.JSONDecoder().raw_decode
    remaining = MAX_BYTES
    left_rows = MAX_LINES
    oldest = None
    for hour, path in sorted(files, reverse=True):
        if hour + 3600 < since - 3600 or hour >= until:
            continue
        try:
            with path.open("rb") as stream:
                while True:
                    if not remaining or not left_rows:
                        if stream.peek(1) or any(since - 7200 <= h < hour for h, _ in files):
                            info.update(truncated=True, oldest_scanned=oldest)
                        return
                    line = stream.readline(remaining)
                    if not line:
                        break
                    left_rows -= 1
                    remaining -= len(line)
                    if b'"kind":"command' not in line and b'"kind": "command' not in line:
                        if b'"kind"' not in line:
                            info["malformed"] += 1
                        continue
                    try:
                        raw = line.decode().strip()
                        row, end = decode(raw)
                        if end != len(raw):
                            raise ValueError
                        if row["kind"] not in ("command", "command.start"):
                            continue
                        if (not isinstance(row["call"], str) or not isinstance(row["command"], str)
                                or not isinstance(row["mode"], str)):
                            raise ValueError
                        if row["kind"] == "command" and (not isinstance(row["code"], str) or type(row["exit"]) is not int):
                            raise ValueError
                        start = row["time"] - row["elapsed_ms"] / 1000
                        if not math.isfinite(start) or row["elapsed_ms"] < 0:
                            raise ValueError
                        for key in ("topics", "work"):
                            if key in row and (not isinstance(row[key], list) or not all(isinstance(x, str) for x in row[key])):
                                raise ValueError
                        if (row.get("seat") is not None and not isinstance(row["seat"], str)
                                or row.get("role") is not None and not isinstance(row["role"], str)):
                            raise ValueError
                    except (ValueError, KeyError, TypeError, OverflowError):
                        info["malformed"] += 1
                        continue
                    if oldest is None or start < oldest:
                        oldest = start
                    if since <= start < until:
                        yield start, row
        except OSError:
            info["unreadable"] = info.get("unreadable", 0) + 1
        finally:
            scanned.update(rows=MAX_LINES-left_rows, bytes=MAX_BYTES-remaining)


def lanes(db):
    result = defaultdict(set)
    for key, board, lane in db.execute("""
        SELECT topic, board, lane FROM linked_topics
        UNION ALL SELECT s.alias, m.board, m.lane FROM members m JOIN seats s ON s.id=m.seat
        WHERE m.lane IS NOT NULL"""):
        result[key].add(f"{board}/{lane}")
    return result


def keys(row, start, by, mapping):
    if by in ("hour", "day"):
        return (math.floor(start / (3600 if by == "hour" else 86400)),)
    if by in ("pr", "issue"):
        for field in ("topics", "work"):
            matches = {v for v in row.get(field, ()) if v.startswith(by + ":")}
            if matches:
                return matches
        return {"-"}
    if by == "lane":
        linked = {lane for topic in row.get("topics", ()) for lane in mapping.get(topic, ())}
        return linked or mapping.get(row.get("seat")) or {"-"}
    return {row.get(by) or "-"} if by else {"all"}


def fold(groups, limit):
    ordered = sorted(groups, key=lambda key: (-len(groups[key]), key))
    if len(ordered) <= limit:
        return [(key, groups[key]) for key in ordered]
    kept = ordered[:limit - 1]
    rest = [sample for key in ordered if key not in kept for sample in groups[key]]
    return [("other (named)" if key == "other" else key, groups[key]) for key in kept] + [("other", rest)]


def command_stats(name, samples):
    values = sorted(s[2] for s in samples)
    modes = {s[1] for s in samples}
    n = len(values)
    return dict(command=name, mode=modes.pop() if len(modes) == 1 else "mixed", count=n, n=n,
                p50_ms=values[(n-1)//2], p95_ms=values[math.ceil(n * .95)-1], max_ms=values[-1],
                outcomes=Counter(s[3] for s in samples), ok=sum(s[4] == 0 for s in samples),
                refused=sum(2 <= s[4] <= 6 for s in samples))


def summarize(store, layers, structured, *, since, until, by=None, seat=None, topic=None):
    if topic:
        from aos.core.topics import resolve
        topic = resolve(layers["project"], topic)
    mapping = lanes(store.db) if by == "lane" else {}
    info = coverage(store.root, layers["runtime"], since, until)
    window = dict(since=since, until=until, covered_from=since, clipped=False)
    groups = defaultdict(list)
    waiting, finished = {}, set()
    help_calls, sessions = Counter(), defaultdict(set)
    total = dict(count=0, unfinished=0, multi=0)
    for start, row in scan(store.root / "logs", window, info):
        if row["kind"] == "command" and row["mode"] == "wait":
            finished.add(row["call"])
        if seat and seat != row.get("seat"):
            continue
        if topic and topic not in row.get("topics", ()) and topic not in row.get("work", ()):
            continue
        targets = keys(row, start, by, mapping) if by else ("all",)
        if row["kind"] == "command.start":
            waiting[row["call"]] = targets
            continue
        total["count"] += 1
        total["multi"] += len(targets) > 1
        mode = row["mode"]
        if isinstance(row.get("flags"), list) and ("--help" in row["flags"] or "-h" in row["flags"]):
            mode = "read"
            help_calls[row["command"]] += 1
            if isinstance(row.get("session"), str) and row["session"]:
                sessions[row["command"]].add(row["session"])
        sample = (row["command"], mode, row["elapsed_ms"], row["code"], row["exit"])
        for key in targets:
            groups[key].append(sample)
    for call, targets in waiting.items():
        if call not in finished:
            total["unfinished"] += 1
            for key in targets:
                groups[key].append(None)
    if by in ("hour", "day"):
        step = 3600 if by == "hour" else 86400
        first = math.floor(window["covered_from"] / step)
        last = math.ceil(until / step)
        for index in range(first, min(first + 101, last)):
            groups.setdefault(index, [])
    if not by:
        groups.setdefault("all", [])
    result = []
    for key, samples in fold(groups, 100):
        if by in ("hour", "day") and key != "other":
            key = stamp(key * step, 13 if by == "hour" else 10)
        paths = defaultdict(list)
        unfinished = samples.count(None)
        for sample in samples:
            if sample:
                paths[sample[0]].append(sample)
        commands = [command_stats(name, batch) for name, batch in fold(paths, 50)]
        result.append(dict(key=key, count=len(samples)-unfinished, unfinished=unfinished, commands=commands))
    report = dict(window=window, by=by or "all", total=total, groups=result, coverage=info)
    total["help_calls"] = help_calls.total()
    report["help"] = [dict(command=k, calls=n, sessions=len(sessions[k])) for k, n in help_calls.most_common()]
    return report if structured else render(report)


def render(report):
    window, info, total = report["window"], report["coverage"], report["total"]
    grouping = "current lanes" if report["by"] == "lane" else report["by"]
    lines = [f"window {stamp(window['since'])}Z → {stamp(window['until'])}Z · {total['count']} commands · "
             f"{total['unfinished']} unfinished · by {grouping} · multi: {total['multi']}"]
    if window["clipped"]:
        lines[0] += f" · covered from {stamp(window['covered_from'])}Z (log retention)"
    if info["truncated"]:
        oldest = info["oldest_scanned"]
        lines[0] += f" · scan stopped at {stamp(oldest) if oldest is not None else 'unknown'}. Use --until to read older rows."
    def counts(values):
        return ", ".join(f"{k} {v}" for k, v in sorted(values.items())) or "none"

    levels = info["levels"]
    level = "debug" if info["debug"] else "incomplete"
    scanned = info["scanned"]
    lines.append(f"coverage {level} · runtime {levels['runtime']} · roles {counts(levels['roles'])} · "
                 f"losses {counts(info['losses'])} · untimed {info['losses_untimed']} · "
                 f"malformed {info['malformed']} · scanned {scanned['rows']} rows {scanned['bytes']} bytes")
    if info["log_gap"] is not None:
        lines[-1] += f" · log pruned before {stamp(info['log_gap'])}Z"
    if info.get("unreadable"):
        lines[-1] += f" · unreadable files {info['unreadable']}"
    history = info["history"]
    oldest = stamp(history["oldest"]) + "Z" if history["oldest"] is not None else "unknown"
    lines.append(f"history from {oldest} · losses {counts(history['losses'])} · sequence gaps: aos events status")
    if report["help"]:
        lines.append(f"\nHelp calls · {total['help_calls']} total · distinct known sessions")
        for row in report["help"]:
            lines.append(f"  {row['command']}  {row['calls']} calls  {row['sessions']} sessions")
    for group in report["groups"]:
        lines.append(f"\n{group['key']} · {group['count']} commands · {group['unfinished']} unfinished")
        if not group["commands"]:
            continue
        width = max(7, *(len(row["command"]) for row in group["commands"]))
        lines.append(f"  {'command':<{width}}  mode       count      ok  refused  failed     p50 ms     p95 ms     max ms")
        for row in group["commands"]:
            failed = row["n"] - row["ok"] - row["refused"]
            lines.append(f"  {row['command']:<{width}}  {row['mode']:<9} {row['n']:6} {row['ok']:7} "
                         f"{row['refused']:8} {failed:7} {row['p50_ms']:10.3f} {row['p95_ms']:10.3f} {row['max_ms']:10.3f}")
    return "\n".join(lines)

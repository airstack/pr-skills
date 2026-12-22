"""Version 1 broker evidence. The visible table is never a source of facts."""

lazy import re
lazy from datetime import datetime, UTC
lazy from urllib.parse import quote, unquote

HEADER = "<!-- aos:test-evidence"
MARKER = "<!-- aos:test "
REQUIRED = "suite run head tree result started completed environment".split()
COUNTS = "total passed failed skipped".split()
FIELDS = REQUIRED + COUNTS + ["seat", "role"]


def encode(value):
    return quote(str(value), safe="/:").replace("--", "%2D%2D")


def instant(value):
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError
    return t.astimezone(UTC)


def decode(line):
    if not line.endswith(" -->"):
        raise ValueError
    row = {}
    for token in line[len(MARKER):-4].split(" "):
        key, _, raw = token.partition("=")
        value = unquote(raw, errors="strict")
        if (key in row or key not in [*FIELDS, "v"] or not value or
                not value.isprintable() or encode(value) != raw):
            raise ValueError
        if key in COUNTS:
            if not re.fullmatch("[0-9]{1,13}", value) or int(value) > 10**12:
                raise ValueError
            value = int(value)
        row[key] = value
    if row.pop("v", None) != "1" or not all(k in row for k in REQUIRED):
        raise ValueError
    if any(k in row for k in COUNTS):
        if not all(k in row for k in COUNTS) or row["total"] != sum(row[k] for k in COUNTS[1:]):
            raise ValueError
    if any(not re.fullmatch("[0-9a-f]{40}", row[k]) for k in ("tree", "head")):
        raise ValueError
    if any(len(row[k]) > 128 or " " in row[k] for k in ("run", "suite")):
        raise ValueError
    if len(row["environment"]) > 32 or row["result"] not in ("passed", "failed"):
        raise ValueError
    if instant(row["started"]) > instant(row["completed"]):
        raise ValueError
    return row


def header(repo, number):
    return f"{HEADER} v=1 provider=test-broker repo={encode(repo)} pr={number} -->"


def parse(body, repo, number):
    lines = body.splitlines()
    if not lines or lines[0] != header(repo, number):
        raise ValueError
    records = []
    for line in lines[1:]:
        if not line.startswith("<!-- aos:test"):
            break
        if not line.startswith(MARKER):
            raise ValueError
        records.append(decode(line))
    if not records:
        raise ValueError
    return records


def merge(stored, incoming, head):
    unique = {}
    for r in [*stored, *incoming]:
        key = r["suite"], r["run"]
        old = unique.get(key)
        if old and any(r[k] != old[k] for k in ("result", "head", "tree")):
            raise ValueError(f"conflicting records for run {r['run']}")
        unique[key] = r
    groups = {}
    for r in unique.values():
        groups.setdefault(r["suite"], []).append(r)
    def order(r):
        return r["head"] == head, instant(r["started"]), r["run"]
    return [r for suite in sorted(groups)
            for r in sorted(groups[suite], key=order, reverse=True)[:3]]


def escape(text):
    for char in "&<>|`@":
        text = text.replace(char, f"&#{ord(char)};")
    return text


def render(records, repo, number):
    lines = [header(repo, number)]
    table = ["### Test evidence · test-broker", "",
             "Completed whole-suite runs that matched the head commit and its Git tree. Newest first per suite. Published by AOS.",
             "", "| Suite | Result | Head | Tree | Run | Where | Started (UTC) | Time | Tests |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in records:
        fields = " ".join(f"{k}={encode(r[k])}" for k in FIELDS if k in r)
        line = MARKER + "v=1 " + fields + " -->"
        decode(line)
        lines.append(line)
        start = instant(r["started"])
        seconds = int((instant(r["completed"]) - start).total_seconds())
        minutes, secs = divmod(seconds, 60)
        duration = (f"{minutes}m " if minutes else "") + f"{secs}s"
        counts = "—"
        if "total" in r:
            counts = " · ".join(f"{r[k]:,} {k}" for k in COUNTS[1:] if r[k] or k == "passed")
        cells = [r["suite"], r["result"], r["head"], r["tree"], r["run"],
                 r["environment"], start.strftime("%Y-%m-%d %H:%M"), duration, counts]
        table.append("| " + " | ".join(map(escape, cells)) + " |")
    body = "\n".join(lines + table)
    if len(body) >= 60000:
        raise ValueError("evidence too large")
    return body


def description(r):
    text = f"{r['result']} · run {r['run']} · tree {r['tree'][:7]}"
    if "passed" in r:
        text += f" · {r['passed']} passed"
    return text[:140]

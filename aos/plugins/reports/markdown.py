"""Small line-based contract for local Markdown reports. No YAML or transcript reader."""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

HEADINGS = ("Summary", "Biting", "Worked", "Proposals", "Numbers")
TAGGED = HEADINGS[1:4]
TARGET = re.compile(r"^\[([^\]]+)\]\s*(.*)$")


def timestamp(value):
    try:
        moment = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)


def since(value):
    match = re.fullmatch(r"(\d+)([dh])", value)
    if match:
        return datetime.now(UTC) - timedelta(
            hours=int(match[1]) * (24 if match[2] == "d" else 1)
        )
    result = timestamp(value)
    if result is None:
        raise ValueError
    return result


def skeleton(meta):
    fields = [f"{name}: {value}" for name, value in meta.items()]
    return "\n".join(
        ["---", *fields, "---", "", *(f"## {name}\n" for name in HEADINGS)]
    )


@dataclass
class Report:
    path: Path
    date: datetime
    fields: dict
    sections: dict
    errors: list

    def bullets(self, heading):
        result = []
        for line in self.sections.get(heading, ()):
            if line.startswith("- "):
                result.append(line[2:].strip())
            elif line.startswith("  ") and result:
                result[-1] += " " + line.strip()
        return result

    def problems(self):
        errors = list(self.errors)
        if self.fields.get("kind") != "session":
            errors.append("expected kind session")
        if not self.fields.get("role"):
            errors.append("missing role")
        if not timestamp(self.fields.get("ended")):
            errors.append("missing or invalid end time")
        for heading in HEADINGS:
            if heading not in self.sections:
                errors.append(f"missing ## {heading}")
        if not any(s.strip() for s in self.sections.get("Summary", ())):
            errors.append("Summary is empty")
        count = 0
        for name in TAGGED:
            for line in self.bullets(name):
                count += 1
                match = TARGET.match(line)
                if not match or not match[1].strip() or not match[2].strip():
                    errors.append(f"{name} needs a [target] and text")
        if not count:
            errors.append("Biting, Worked and Proposals are all empty")
        return errors


def parse(path, text):
    errors = []
    fields = {}
    lines = text.splitlines()
    if lines[:1] == ["---"] and "---" in lines[1:]:
        end = lines.index("---", 1)
        for line in lines[1:end]:
            name, sep, value = line.partition(":")
            name = name.strip()
            if not name or not sep or name in fields:
                errors.append("invalid or duplicate field")
            else:
                fields[name] = value.strip()
        lines = lines[end + 1 :]
    else:
        errors.append("missing front matter")
    if len(lines) > 120:
        errors.append("body exceeds 120 lines")
    sections = {}
    title = None
    for line in lines:
        if line.startswith("## "):
            title = line[3:].strip()
            if title in sections:
                errors.append("duplicate heading")
            sections[title] = []
        elif title:
            sections[title].append(line)
    date = None
    for key in ("ended", "until", "date", "started"):
        date = timestamp(fields.get(key))
        if date:
            break
    if not date:
        date = (
            timestamp(path.stem[:10])
            or timestamp(path.parent.name)
            or datetime.min.replace(tzinfo=UTC)
        )
    return Report(path, date, fields, sections, errors)


def digest(rows):
    groups = defaultdict(list)
    yield f"# Session reports ({len(rows)})\n"
    yield "| ended | role | lane | turns | out tok | cache hit | peak ctx | compactions | subagents | file |"
    yield "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
    for row in rows:
        f = row.fields
        cells = [
            f.get(k) or "?"
            for k in (
                "role",
                "lane",
                "turns",
                "tokens_output",
                "cache_hit",
                "peak_context",
                "compactions",
                "subagents",
            )
        ]
        yield (
            "| "
            + " | ".join(
                v.replace("|", r"\|")
                for v in [f"{row.date:%Y-%m-%dT%H:%MZ}", *cells, row.path.name]
            )
            + " |"
        )
        who = (
            (f.get("role") or "?")
            + ("/" + f["lane"] if f.get("lane") else "")
            + f"@{row.date:%m-%d}"
        )
        for name in TAGGED:
            for item in row.bullets(name):
                match = TARGET.match(item)
                key, body = (
                    (match[1].strip(), match[2]) if match else ("untagged", item)
                )
                groups[key].append(f"- {name.lower()} · {body[:240]} ({who})")
        summary = " ".join(
            x.strip() for x in row.sections.get("Summary", []) if x.strip()
        )
        if summary:
            groups["_summaries"].append(f"- {who} · {summary[:300]}")
    for key in sorted(groups, key=lambda k: (k == "_summaries", -len(groups[k]), k)):
        yield f"\n## [{key}] ({len(groups[key])})"
        yield from groups[key]

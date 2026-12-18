"""Public scoped decisions. No free-form mail, instructions or override reasons."""

import base64
import json
import re
from uuid import uuid4

TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
_PREFIX = "<!-- scoped-work:"
_MARKER = re.compile(r"<!-- scoped-work:v1 ([A-Za-z0-9_-]+) -->")
_FAMILIES = {
    "assignment": {"assign", "handoff", "release"},
    "freeze": {"hold", "pause", "resume", "drain"},
    "landing": {"queue", "dequeue", "landed"},
    "plan": {"plan", "group"},
    **{name: {name} for name in ("defer", "priority", "ruling")},
}
_TOKEN_FIELDS = {
    "id",
    "action",
    "owner",
    "setter",
    "role",
    "lane",
    "condition",
    "default",
    "method",
    "decision",
    "topic",
}
_TIMES = {"at", "until", "review_at"}
_FLAGS = {"auto", "user"}
_OTHER = {"pr", "issues", "depends", "priority", "repo", "head", "target"}
_FIELDS = _TOKEN_FIELDS | _TIMES | _FLAGS | _OTHER


def _number(n):
    return type(n) is int and 0 < n <= 2147483647


def _check(ok):
    if not ok:
        raise ValueError(
            "Invalid scoped board fields. Use public aliases and numeric identifiers."
        )


def validate(row):
    _check(isinstance(row, dict))
    keys = row.keys()
    _check(keys <= _FIELDS | {"scope", "subject", "prior"})
    _check({"action", "id", "at", "scope", "subject", "prior"} <= keys)
    for k in keys & _TOKEN_FIELDS:
        _check(isinstance(row[k], str) and TOKEN.fullmatch(row[k]))
    _check(
        row["prior"] is None
        or isinstance(row["prior"], str)
        and TOKEN.fullmatch(row["prior"])
    )
    for k in keys & _TIMES:
        _check(type(row[k]) is int and 0 <= row[k] < 253402300800)
    for k in keys & _FLAGS:
        _check(type(row[k]) is bool)
    for k in keys & {"issues", "depends"}:
        _check(
            isinstance(row[k], list)
            and len(row[k]) <= 500
            and all(map(_number, row[k]))
        )
    if "pr" in row:
        _check(_number(row["pr"]))
    if "priority" in row:
        _check(type(row["priority"]) is int and 0 <= row["priority"] <= 2147483647)
    for k, pattern in (
        ("head", r"[a-f0-9]{40}(?:[a-f0-9]{24})?"),
        ("repo", r"[\w.-]+/[\w.-]+"),
        ("target", r"[\w./+-]{1,255}"),
    ):
        if k in row:
            _check(isinstance(row[k], str) and re.fullmatch(pattern, row[k]))
    kind = row["action"]
    if kind in ("assign", "handoff"):
        _check({"owner", "until", "role"} <= keys)
    if kind in ("hold", "pause", "drain", "defer", "ruling"):
        _check("until" in row)
    if kind == "drain":
        _check("review_at" in row)
    if kind in ("plan", "group"):
        _check(row.get("issues") or row.get("pr"))
    if kind == "priority":
        _check("priority" in row)
    if kind == "ruling":
        _check({"owner", "topic", "default"} <= keys)
    if kind in _FAMILIES["landing"] or kind == "defer":
        _check("pr" in row)
    if kind == "queue":
        _check({"repo", "head", "target", "method", "auto"} <= keys)
    _check((row["scope"], row["subject"]) == key(row))
    return row


def key(row):
    kind = row["action"]
    family = next((name for name, kinds in _FAMILIES.items() if kind in kinds), None)
    _check(family)
    if row.get("pr"):
        scope, work = "pr", str(row["pr"])
    elif row.get("issues"):
        scope, work = "issues", ",".join(map(str, sorted(row["issues"])))
    elif row.get("lane"):
        scope, work = "lane", row["lane"]
    else:
        scope, work = "fleet", "all"
    qualifier = (
        row.get("role", "owner")
        if family == "assignment"
        else row.get("topic", "")
        if kind == "ruling"
        else ""
    )
    return scope, f"{scope}/{work}/{family}/{qualifier}"


def prepare(fields, records, now, setter):
    row = {k: v for k, v in fields.items() if v is not None}
    row.setdefault("id", uuid4().hex)
    row.setdefault("at", int(now))
    row.setdefault("setter", setter)
    if row["action"] in _FAMILIES["assignment"]:
        row.setdefault("role", "owner")
    if row["action"] == "queue":
        row.setdefault("auto", False)
    row["scope"], row["subject"] = key(row)
    row["prior"] = fields.get(
        "prior",
        next(
            (r["id"] for r in reversed(records) if r["subject"] == row["subject"]), None
        ),
    )
    return validate(row)


def encode(row):
    payload = json.dumps(
        validate(row), separators=(",", ":"), ensure_ascii=False
    ).encode()
    data = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"{_PREFIX}v1 {data} -->"


def replay(comments):
    """Use GitHub comment order, never a writer's clock, to break ties."""
    records, conflicts, warnings = [], [], []
    latest, seen = {}, {}
    for comment in sorted(comments, key=lambda c: c.id):
        if not comment.body.startswith(_PREFIX):
            continue
        match = _MARKER.match(comment.body)
        if not match:
            warnings.append(
                f"Unknown or malformed scoped record version at {comment.url}"
            )
            continue
        try:
            data = base64.urlsafe_b64decode(match[1] + "===")
            row = validate(json.loads(data.decode()))
        except (ValueError, RecursionError):
            warnings.append(f"Invalid scoped record at {comment.url}")
            continue
        uid, subject = row["id"], row["subject"]
        if uid in seen:
            if seen[uid] != row:
                warnings.append(f"Conflicting decision ID at {comment.url}")
            continue
        seen[uid] = row
        first = latest.get(subject)
        if row["prior"] != (first and first["id"]):
            conflicts.append({"attempt": row, "recommended": first})
            warnings.append(
                f"Concurrent decision at {comment.url}. Inspect the first valid decision."
            )
            continue
        latest[subject] = row
        records.append(row)
    return {
        "records": records,
        "conflicts": conflicts,
        "warnings": warnings,
        "complete": len(warnings) == len(conflicts),
    }

"""Public v2 test reports. Only structured fields cross the forge boundary."""

import re
from collections import defaultdict
from datetime import datetime
from urllib.parse import quote, unquote

from aos.forge import ForgeError
from aos.native.accounts import trusted
from aos.native.attribution import fields
from aos.observe import trace

from .context import actor
from .signature import publisher, signed

PREFIX = "<!-- @aos action=test "
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
COUNTS = ("total", "passed", "failed", "skipped")
CONTEXT = ("head", "suite", "base", "candidate", "environment", "definition", "inputs")
PUBLIC = (*CONTEXT, "run", "attempt", "started", "completed", "result", *COUNTS)
_FIELDS = {
    *PUBLIC,
    "provider",
    "repo",
    "pr",
    "agent",
    "skill",
    "round",
    "model",
    "machine",
    "v",
}
_RESULTS = {
    "passed",
    "failed",
    "pending",
    "skipped",
    "unknown",
    "timed_out",
    "cancelled",
    "neutral",
}


def stamp(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("timestamp requires timezone")
    return moment


def _validate(row):
    if (
        not all(row.get(k) for k in ("repo", "run", "suite", "provider"))
        or row.get("v") != "2"
        or not PROVIDER.fullmatch(row["provider"])
        or row["provider"] == "hosted"
        or row.get("result") not in _RESULTS
        or any(
            not SHA.fullmatch(row[k]) for k in ("head", "base", "candidate") if k in row
        )
        or not row.get("head")
        or any(not v or not v.isprintable() or len(v) > 512 for v in row.values())
    ):
        raise ValueError("invalid test report")
    stamp(row["started"])
    if "completed" in row:
        stamp(row["completed"])
    for key in ("attempt", "pr", *COUNTS):
        if key in COUNTS and key not in row:
            continue
        if not re.fullmatch(r"[0-9]{1,18}", row[key]) or int(row[key]) < (
            key not in COUNTS
        ):
            raise ValueError("invalid report number")
        row[key] = int(row[key])
    return row


def tags(body):
    """Keep partial fields to scope malformed records to the affected selection."""
    for line in body.splitlines():
        if not line.startswith(PREFIX):
            break
        row = {}
        try:
            for token in line[len(PREFIX) :].removesuffix(" -->").split():
                key, value = token.split("=", 1)
                if (
                    key in row
                    or key not in _FIELDS
                    or re.search(r"%(?![a-fA-F0-9]{2})|[<>]|--", value)
                ):
                    raise ValueError
                row[key] = unquote(value, errors="strict")
            if not line.endswith(" -->"):
                raise ValueError
            _validate(row)
        except (ValueError, KeyError):
            yield row, False
        else:
            yield row, True


def _tag(row):
    def encode(value):
        return quote(str(value), safe="/:").replace("--", "%2D%2D")

    return PREFIX + " ".join(f"{k}={encode(v)}" for k, v in row.items()) + " -->"


def latest(rows):
    """Select the highest attempt for each run tied at the newest start."""
    starts = {}
    attempts = {}
    for row in rows:
        run = row["run"]
        start = stamp(row["started"])
        starts[run] = min(start, starts.get(run, start))
        attempts[run] = max(row["attempt"], attempts.get(run, 0))
    newest = max(starts.values())
    return {(run, attempts[run]) for run, start in starts.items() if start == newest}


def _merge(rows, head):
    attempts = {}
    for row in rows:
        key = tuple(row.get(k) for k in (*CONTEXT, "run", "attempt"))
        old = attempts.get(key)
        if old and old["result"] != "pending":
            if row["result"] not in ("pending", old["result"]):
                raise ValueError("conflicting terminal results")
            continue
        attempts[key] = row
    groups = defaultdict(list)
    for row in attempts.values():
        groups[tuple(row.get(k) for k in CONTEXT)].append(row)
    current, history = [], []
    for group in groups.values():
        selected = latest(group)
        for row in group:
            if row["head"] == head and (row["run"], row["attempt"]) in selected:
                current.append(row)
            else:
                history.append(row)
    history.sort(
        key=lambda r: (r["head"] == head, stamp(r["started"]), r["attempt"]),
        reverse=True,
    )
    return current, history


def _render(rows):
    lines = [_tag(row) for row in rows]
    for row in rows:
        # Use encoded labels for untrusted markdown, including @mentions.
        suite = quote(row["suite"])
        run = quote(row["run"])
        counts = " · ".join(f"{row[k]:,} {k}" for k in COUNTS if k in row)
        lines.append(
            f"{suite} {row['result']} · {row['provider']} run {run} · {row['head'][:7]}"
            + (f" · {counts}" if counts else "")
        )
    return "\n".join(lines)


_OMITTED = "Older test history omitted."


def _fit(current, history, trimmed, footer=""):
    """Never remove a current context to make room for history."""
    for count in range(min(len(history), 8), -1, -1):
        rows = current + history[:count]
        if not rows:
            break
        body = signed(_render(rows), footer)
        if trimmed or count < len(history):
            body += "\n" + _OMITTED
        if len(body) <= 65536:
            return body, rows
    raise ValueError("report too large")


def _own(api, pr, provider, viewer):
    comments = api.comments(pr.number)
    if not comments.complete:
        raise ValueError("incomplete comments")
    reports = []
    rows = []
    for comment in comments.items:
        if comment.author != viewer:
            continue
        block = list(tags(comment.body))
        if not block or block[0][0].get("provider") != provider:
            continue
        for row, valid in block:
            if (
                not valid
                or row["provider"] != provider
                or row["repo"] != pr.repository.name
                or row["pr"] != pr.number
            ):
                raise ValueError("cannot safely edit mixed report")
            rows.append(row)
        reports.append(comment)
    return min(reports, key=lambda c: c.id, default=None), rows


def publish(api, pr, provider, records):
    """Batch one provider's results. Reconcile the union after a racing edit."""
    if not records:
        return {"state": "missing", "detail": "No matching results"}
    try:
        if not PROVIDER.fullmatch(provider) or provider == "hosted":
            raise ValueError
        viewer = api.viewer()
        if not viewer:
            raise ValueError
        config = trusted(api.client.root)
        identity = actor()
        common = {
            "provider": provider,
            "repo": pr.repository.name,
            "pr": str(pr.number),
        }
        incoming = [
            _validate(
                {
                    **fields(
                        config,
                        {
                            **identity,
                            **{
                                k: str(record[k])
                                for k in ("skill", "agent")
                                if record.get(k)
                            },
                        },
                    ),
                    **common,
                    **{k: str(record[k]) for k in PUBLIC if record.get(k) is not None},
                    "v": "2",
                }
            )
            for record in records
        ]
        previous, existing = _own(api, pr, provider, viewer)
        footer = publisher(config, "pr.tests")["signature"]
        trimmed = False
        for attempt in range(3):
            trimmed = trimmed or bool(previous and previous.body.endswith(_OMITTED))
            current, history = _merge([*existing, *incoming], pr.head)
            body, rows = _fit(current, history, trimmed, footer)
            # A retry by a different agent must not take credit for unchanged results.
            if previous and [row for row, _ in tags(previous.body)] == rows:
                state = "observed" if attempt else "unchanged"
                trace.event(
                    "test_provider.publish",
                    result=state,
                    provider=str(provider)[:64],
                    count=len(records),
                )
                return {"state": state, "detail": previous.url}
            if attempt == 2:
                break
            try:
                if previous:
                    api.edit_comment(previous, body)
                else:
                    api.comment(pr, body, marker=PREFIX)
            except ForgeError as exc:
                if not exc.uncertain:
                    raise
            incoming = rows
            previous, existing = _own(api, pr, provider, viewer)
            if previous is None:
                break
    except (ForgeError, ValueError, KeyError, TypeError):
        pass
    trace.event("test_provider.publish", result="unknown", provider=str(provider)[:64])
    retry = (
        f"aos {provider} publish {pr.number}"
        if isinstance(provider, str) and PROVIDER.fullmatch(provider)
        else "check provider ID"
    )
    return {"state": "unknown", "detail": f"Publication unconfirmed. Retry {retry}"}

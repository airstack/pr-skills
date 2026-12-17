"""Import a stopped capture as evidence. Never execute captured commands."""

import json
from collections import Counter

import msgspec

from aos.plugins import Signal


def records(path):
    if path.is_dir():
        previous = path / "previous.jsonl"
        paths = ([previous] if previous.exists() else []) + [path / "current.jsonl"]
    else:
        paths = [path]
    for segment in paths:
        with segment.open("rb") as stream:
            for line in stream:
                try:
                    yield json.loads(line)
                except (ValueError, RecursionError):
                    yield None


def parse_change(row) -> Signal | str | None:
    """Return a typed fact, a diagnostic code or None for an unrelated change."""
    source = row.get("source"), row.get("op")
    if source == ("forge", "tag"):
        if not row.get("action"):
            return "unclassified_tags"
        if row["action"] != "directive":
            return None
        fields = {
            "type": "board.directive",
            "board": row.get("target"),
            "comment": row.get("comment"),
            "lane": row.get("target_lane"),
        }
    elif source == ("review", "attest"):
        if row.get("changed") is not True:
            return (
                "review_retries"
                if row.get("changed") is False
                else "unknown_review_change"
            )
        fields = dict(
            type="review.attested",
            **{k: row.get(k) for k in ("pr", "head", "plan", "reviewer", "verdict")},
        )
    else:
        return None
    try:
        return msgspec.convert(fields, Signal, strict=True)
    except msgspec.ValidationError:
        return "incomplete_signals"


def project(rows, store):
    stats = Counter()
    for row in rows:
        if not isinstance(row, dict) or row.get("schema") != 1:
            stats["unknown"] += 1
            continue
        if row.get("kind") != "change":
            continue
        signal = parse_change(row)
        if isinstance(signal, str):
            stats["retry" if signal == "review_retries" else "unknown"] += 1
        elif signal is not None:
            stats[store.apply(signal)] += 1
    return dict(stats)

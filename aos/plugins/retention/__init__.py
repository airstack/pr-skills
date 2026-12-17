"""Operator-selected, bounded compaction of terminal state."""

from typing import Annotated

import msgspec

from aos.core.api import Name, Operation, Refused, Wire, encode
from aos.core.registry import digest
from aos.core.types import Number

from . import maintenance
from .rules import landed, retired


class Target(Wire):
    pr: Number | None = None
    seats: Annotated[tuple[Name, ...], msgspec.Meta(max_length=16)] = ()


class Apply(Target, kw_only=True):
    digest: Name


class Summary(Wire):
    digest: Name
    resources: int
    before_bytes: int
    after_bytes: int


def plan(ctx, p):
    seats = sorted(set(p.seats))
    if (not p.pr and not seats) or len(seats) != len(p.seats):
        raise Refused("retention.invalid_target")
    changes = {}
    for seat in seats:
        retired(ctx, seat, changes)
    if p.pr:
        landed(ctx, p.pr, changes)
    before = after = 0
    for key, value in changes.items():
        if ctx.pending(key):
            raise Refused("retention.pending")
        original = ctx.get(key)
        before += len(encode(original)) if original is not None else 0
        after += len(encode(value)) if value is not None else 0
    summary = {
        "digest": digest([p.pr, seats, ctx.seen, changes]),
        "resources": len(changes),
        "before_bytes": before,
        "after_bytes": after,
    }
    return summary, changes


def preview(ctx, p):
    return plan(ctx, p)[0]


def apply(ctx, p):
    summary, changes = plan(ctx, p)
    if summary["digest"] != p.digest:
        raise Refused("retention.stale_preview")
    for key, value in changes.items():
        if value is None:
            ctx.delete(key)
        else:
            ctx.put(key, value)
    return summary


operations = (
    maintenance.operation,
    Operation(
        "retention.preview",
        Target,
        preview,
        ("operator",),
        "retention.batch.previewed",
        Summary,
        kind="read",
    ),
    Operation(
        "retention.apply",
        Apply,
        apply,
        ("operator",),
        "retention.batch.applied",
        Summary,
    ),
)

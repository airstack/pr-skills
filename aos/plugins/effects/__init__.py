"""Durable intent before external I/O. A missing reply never authorizes a retry."""

from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Operation, Refused, Rev, Wire
from aos.core.registry import digest
from aos.core.types import Number

from ..controls import guard

Kind = Literal[
    "launch",
    "cancel",
    "monitor",
    "wake",
    "draft",
    "post",
    "commit",
    "push",
    "ready",
    "update",
    "merge",
]
Field = Annotated[str, msgspec.Meta(min_length=1, max_length=512)]
ROLES = (
    "director",
    "owner",
    "reviewer",
    "implementer",
    "merger",
    "coordinator",
    "ruler",
    "queue",
    "work-on-issue",
)


class Prepare(Wire):
    kind: Kind
    target: Field
    revision: Field
    fingerprint: Field
    intent: Rev = 0
    pr: Number | None = None
    issue: Number | None = None
    lane: Name | None = None


class Resolve(Wire):
    key: Name
    attempt: Number
    outcome: Literal["done", "absent"]
    evidence: Field


class Lookup(Wire):
    key: Name


class Receipt(Wire):
    key: Name
    attempt: Number
    phase: Literal["pending", "done", "absent"]


def index(ctx, key, row, add):
    for kind in ("seat", "pr", "issue"):
        if row[kind] is None:
            continue
        path = f"effects/{kind}/{row[kind]}"
        entries = ctx.get(path) or {}
        if add:
            if len(entries) >= 256:
                raise Refused("effect.reconcile_pending")
            entries[key] = row["kind"]
        else:
            entries.pop(key, None)
        if entries:
            ctx.put(path, entries)
        else:
            ctx.delete(path)


def prepare(ctx, p, *, managed=True):
    if p.kind != "cancel":
        for action in ("commit", "push", "update") if p.kind == "update" else (p.kind,):
            guard(ctx, pr=p.pr, issue=p.issue, lane=p.lane, action=action)
    owner = ctx.actor.seat
    while not ctx.get("assignment/" + owner):
        parent = (ctx.get("seat/" + owner) or {}).get("parent")
        if not parent:
            break
        owner = parent
    assignment = ctx.get("assignment/" + owner)
    if assignment and (
        assignment.get("frozen") or assignment.get("phase") == "released"
    ):
        raise Refused("effect.inactive_assignment")
    if assignment and p.kind != "cancel":
        from ..scheduler import guard as check_assignment

        for action in ("commit", "push", "update") if p.kind == "update" else (p.kind,):
            check_assignment(
                ctx,
                owner,
                pr=p.pr,
                issue=p.issue,
                write=action in {"commit", "push", "ready", "merge", "update", "draft"},
                land=action == "merge",
                action=action,
            )
    key = digest([owner, p.kind, p.target, p.revision, p.intent])
    path = "effect/" + key
    old = ctx.get(path)
    fingerprint = digest([p.fingerprint, p.pr, p.issue, p.lane])
    if old:
        if old["fingerprint"] != fingerprint or old["seat"] != ctx.actor.seat:
            raise Refused("effect.intent_reused")
        if old["phase"] != "absent":
            raise Refused("effect." + old["phase"])
    result = {
        "key": key,
        "phase": "pending",
        "attempt": (old or {}).get("attempt", 0) + 1,
    }
    row = {
        **result,
        "managed": managed,
        "owner": owner,
        "seat": ctx.actor.seat,
        "execution": ctx.actor.execution,
        "kind": p.kind,
        "pr": p.pr,
        "issue": p.issue,
        "fingerprint": fingerprint,
    }
    ctx.put(path, row)
    index(ctx, key, row, True)
    return result


def authorized(ctx, key):
    row = ctx.get("effect/" + key)
    if not row:
        raise Refused("effect.missing")
    parent = (ctx.get("seat/" + row["seat"]) or {}).get("parent")
    if ctx.actor.role != "operator" and ctx.actor.seat not in (row["seat"], parent):
        raise Refused("effect.outside_assignment")
    return row


def lookup(ctx, p):
    row = authorized(ctx, p.key)
    return {k: row[k] for k in ("key", "attempt", "phase")}


def reconcile(ctx, p):
    row = authorized(ctx, p.key)
    if not p.evidence.strip() or row["attempt"] != p.attempt:
        raise Refused("effect.stale_or_missing_proof")
    proof = digest(p.evidence)
    if row["phase"] == "pending":
        index(ctx, p.key, row, False)
        ctx.put(
            "effect/" + p.key,
            {
                **row,
                "phase": p.outcome,
                "proof": proof,
                "resolved_by": ctx.actor.execution,
            },
        )
    elif row["phase"] != p.outcome or row.get("proof") != proof:
        raise Refused("effect.conflicting_proof")
    return lookup(ctx, p)


def prepare_manual(ctx, p):
    return prepare(ctx, p, managed=False)


def reconcile_manual(ctx, p):
    if authorized(ctx, p.key).get("managed"):
        raise Refused("effect.provider_reconciliation_required")
    return reconcile(ctx, p)


operations = (
    Operation(
        "effect.prepare",
        Prepare,
        prepare_manual,
        ROLES,
        "effect.prepared",
        Receipt,
        replay="resource",
    ),
    Operation(
        "effect.status",
        Lookup,
        lookup,
        (*ROLES, "operator"),
        "effect.inspected",
        Receipt,
        kind="read",
    ),
    Operation(
        "effect.reconcile",
        Resolve,
        reconcile_manual,
        (*ROLES, "operator"),
        "effect.reconciled",
        Receipt,
        repair=True,
        replay="resource",
    ),
)

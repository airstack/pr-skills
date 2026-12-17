"""Read one consistent state snapshot. No status row grants permission to land."""

from collections import Counter
from typing import Annotated

import msgspec

from aos.core.api import Name, Operation, Refused, Rev, Wire
from aos.core.identity import active_seats
from aos.core.types import Head, Number
from aos.plugins.scheduler import readers
from aos.plugins.scheduler.contracts import Branch, PullRequest, Signals
from aos.plugins.scheduler.evidence import FRESH_MS


class Page(Wire):
    after: Rev = 0
    limit: Annotated[int, msgspec.Meta(ge=1, le=40)] = 20
    generation: Number | None = None
    lane: Name | None = None


class Info(Wire):
    generation: Number | None
    age_ms: int | None
    fresh: bool
    incomplete: bool
    gap_count: int


class Row(Wire):
    pr: Number
    state: str
    head: Head
    branch: Branch
    issues: list[Number]
    signals: Signals | None
    owner: Name | None
    lane: Name | None
    review: str | None
    plan: Name | None
    signed_plan: bool
    landing: str | None
    holds: list[str]


class Details(Info):
    row: Row


class Sweep(Info):
    rows: list[Row]
    more: bool
    after: Rev


class Empty(Wire):
    pass


class Summary(Info):
    seats: dict[str, int]
    assignments: dict[str, int]
    open_prs: int | None
    issues_reserved: int
    landing: dict[str, int]
    paused: bool
    handoffs: int
    pending_effects: int
    decisions: int


def info(ctx, pr=None):
    source = ctx.get("scheduler/source") or {}
    checkpoint = source.get("sweep") or {}
    gaps = checkpoint.get("gaps", ())
    incomplete = not source or not checkpoint.get("inventory", True) or bool(gaps)
    stamp = source.get("polled_ms", source.get("started_ms"))
    age = ctx.now_ms - stamp if stamp else None
    covered = (
        not incomplete
        if pr is None
        else pr not in gaps and (not checkpoint or pr in source.get("checked", ()))
    )
    return {
        "generation": source.get("generation"),
        "age_ms": age,
        "fresh": covered and age is not None and 0 <= age < FRESH_MS,
        "incomplete": incomplete,
        "gap_count": len(gaps),
    }


def row(ctx, pr):
    item = ctx.get(f"scheduler/pr/{pr}")
    if not item:
        raise Refused("project.observation_required")
    marker = ctx.get(f"reservation/pr/{pr}") or {}
    owner = marker.get("owner")
    work = ctx.get("assignment/" + owner) if owner else {}
    if ctx.actor.role == "owner" and ctx.actor.seat != owner:
        raise Refused("project.outside_scope")
    if not isinstance(work, dict) or (owner and pr not in work["prs"]):
        raise Refused("project.assignment_changed")
    lane = work.get("lane")
    review = ctx.get(f"review/{pr}") or {}
    signoff = ctx.get(f"signoff/{pr}") or {}
    current = (
        review.get("head") == item["head"]
        and review.get("status") != "stale"
        and review.get("owner") == owner
    )
    phase = (ctx.get(f"landing/pr/{pr}") or {}).get("phase")
    lease = ctx.get("landing/lease") or {}
    issues = sorted(set(item["issues"]).union(work.get("issues", ())))
    selectors = ["fleet", f"pr/{pr}", *(f"issue/{n}" for n in issues)]
    if lane:
        selectors.append("lane/" + lane)
    if owner:
        selectors.append("seat/" + owner)
    holds = [
        s
        for s in selectors
        if any(
            (ctx.get("control/" + s + suffix) or {}).get("active")
            for suffix in ("", "/merge")
        )
    ]
    return {
        **{k: item[k] for k in ("pr", "head", "branch", "issues", "state")},
        "signals": item.get("signals"),
        "owner": owner,
        "lane": lane,
        "review": review.get("status") if current else ("stale" if review else None),
        "plan": review.get("id") if current else None,
        "signed_plan": bool(
            current
            and signoff.get("head") == item["head"]
            and signoff.get("owner") == owner
            and signoff.get("plan") == review["id"]
        ),
        "landing": lease["phase"] if lease.get("pr") == pr else phase,
        "holds": holds,
    }


def status(ctx, p):
    return {**info(ctx, p.pr), "row": row(ctx, p.pr)}


def sweep(ctx, p):
    source = ctx.get("scheduler/source")
    if not source:
        raise Refused("project.snapshot_required")
    if p.generation and source["generation"] != p.generation:
        raise Refused("project.snapshot_changed")
    rows = []
    for n in source["prs"]:
        if n <= p.after:
            continue
        item = row(ctx, n)
        if item["state"] != "open":
            raise Refused("project.snapshot_changed")
        if not p.lane or item["lane"] == p.lane:
            rows.append(item)
            if len(rows) > p.limit:
                break
    page = rows[: p.limit]
    return {
        **info(ctx),
        "rows": page,
        "more": len(rows) > p.limit,
        "after": page[-1]["pr"] if page else p.after,
    }


def summary(ctx, p):
    source = ctx.get("scheduler/source")
    seats = list(active_seats(ctx))
    work = [a for a in ctx.scan("assignment/").values() if a["phase"] != "released"]
    lease = ctx.get("landing/lease") or {}
    landing = Counter(
        lease["phase"] if key == f"landing/pr/{lease.get('pr')}" else a["phase"]
        for key, a in ctx.scan("landing/pr/").items()
        if a["phase"] != "landed"
    )
    return {
        **info(ctx),
        "seats": dict(Counter(s["role"] for s in seats)),
        "assignments": dict(Counter(a["phase"] for a in work)),
        "open_prs": len(source["prs"]) if source else None,
        "issues_reserved": len(ctx.scan("reservation/issue/")),
        "landing": dict(landing),
        "paused": bool((ctx.get("control/fleet") or {}).get("active")),
        "handoffs": len(ctx.scan("freeze/")),
        "pending_effects": sum(len(r) for r in ctx.scan("effects/seat/").values()),
        "decisions": len(
            {key for r in ctx.scan("decisions/open/").values() for key in r}
        ),
    }


managers = tuple(role for role in readers if role != "owner")
operations = (
    Operation(
        "project.pr",
        PullRequest,
        status,
        readers,
        "project.pr.inspected",
        Details,
        kind="read",
    ),
    Operation(
        "project.sweep",
        Page,
        sweep,
        managers,
        "project.sweep.inspected",
        Sweep,
        kind="read",
    ),
    Operation(
        "project.status",
        Empty,
        summary,
        managers,
        "project.status.inspected",
        Summary,
        kind="read",
    ),
)

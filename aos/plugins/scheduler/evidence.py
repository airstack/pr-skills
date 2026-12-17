"""One validated forge observation per PR. A missing row never proves closure."""

import msgspec

from aos.core.api import Refused

from .signals import wake

FRESH_MS = 120_000


def recent(source, pr, now_ms):
    """A CI wait needs a verified row even when inventory coverage is incomplete."""
    if "checked" in source:
        return pr in source["checked"] and 0 <= now_ms - source["polled_ms"] < FRESH_MS
    return 0 <= now_ms - source.get("started_ms", 0) < FRESH_MS


def fresh(ctx, *, issues=(), prs=()):
    if ctx.production:
        source = ctx.get("scheduler/source") or {}
        since = source.get("started_ms", 0)
        checkpoint = source.get("sweep") or {}
        if (
            not checkpoint.get("inventory", True)
            or not 0 <= ctx.now_ms - since < FRESH_MS
            or set(issues).intersection(checkpoint.get("issues", ()))
            or set(prs).intersection(checkpoint.get("gaps", ()))
        ):
            raise Refused("scheduler.refresh_required")
        until = since + FRESH_MS
        ctx.valid_until_ms = min(ctx.valid_until_ms or until, until)


def normalized(p):
    return {**msgspec.to_builtins(p), "issues": sorted(set(p.issues))}


def observe(ctx, p):
    if not ctx.provider and (ctx.production or ctx.get("scheduler/source")):
        raise Refused("provider_required")
    key = f"scheduler/pr/{p.pr}"
    current = ctx.get(key)
    row = normalized(p)
    if current != row:
        if current and (
            current["generation"] >= p.generation or current["state"] == "merged"
        ):
            raise Refused("scheduler.obsolete_observation")
        prior = (
            set(current["issues"]) if current and current["state"] == "open" else set()
        )
        linked = set(row["issues"]) if p.state == "open" else set()
        for issue in prior ^ linked:
            index = f"scheduler/linked/{issue}"
            prs = set(ctx.get(index) or ())
            if issue in linked:
                prs.add(p.pr)
            else:
                prs.discard(p.pr)
            if prs:
                ctx.put(index, sorted(prs))
            else:
                ctx.delete(index)
        ctx.put(key, row)
    return {"pr": p.pr, "generation": p.generation}


def observation(ctx, pr):
    fresh(ctx, prs=[pr])
    row = ctx.get(f"scheduler/pr/{pr}")
    if not row:
        raise Refused("scheduler.missing_observation")
    return row


def inspect(ctx, p):
    marker = ctx.get(f"reservation/pr/{p.pr}") or {}
    work = ctx.get("assignment/" + marker["owner"]) if marker else {}
    if ctx.actor.role != "operator" and ctx.actor.seat not in (
        work.get("owner"),
        work.get("root"),
        work.get("supervisor"),
    ):
        raise Refused("scheduler.outside_scope")
    return observation(ctx, p.pr)


def scope(ctx, issues, prs):
    """Include all verified links, refusing to silently claim a second open PR."""
    fresh(ctx)
    linked, included = set(issues), set(prs)
    for pr in included:
        row = observation(ctx, pr)
        if row["state"] != "open":
            raise Refused("scheduler.not_open")
        linked.update(row["issues"])
    fresh(ctx, issues=linked)
    if len(linked) > 64 or len(included) > 64:
        raise Refused("scheduler.scope_too_large")
    for issue in linked:
        if set(ctx.get(f"scheduler/linked/{issue}") or ()) - included:
            raise Refused("scheduler.reconcile_linked_prs")
    return sorted(linked), sorted(included)


def outstanding(ctx, pr):
    return (ctx.get("landing/lease") or {}).get("pr") == pr or (
        ctx.get(f"landing/pr/{pr}") or {}
    ).get("phase") == "queued"


def live_prs(ctx, work):
    """v0.8.5 follow-up rule. Only confirmed terminal PRs leave the reservation."""
    live = set()
    for pr in work["prs"]:
        row = observation(ctx, pr)
        if row["state"] == "open":
            live.add(pr)
        elif outstanding(ctx, pr) or ctx.get(f"effects/pr/{pr}"):
            raise Refused("scheduler.work_outstanding")
    return live


def snapshot(ctx, p):
    source = ctx.get("scheduler/source") or {}
    sweep = source.get("sweep") or {}
    return {
        "generation": source.get("generation", 0),
        "prs": source.get("prs", []),
        "gaps": sweep.get("gaps", []),
        "incomplete": not sweep.get("inventory", True) or bool(sweep.get("gaps")),
        "sweep": sweep if ctx.provider and sweep else None,
    }


def synchronize(ctx, p):
    """Compare generations after the forge read and replace indexes atomically."""
    prior = ctx.get("scheduler/source") or {}
    if not 0 <= ctx.now_ms - p.started_ms < FRESH_MS or p.started_ms < prior.get(
        "polled_ms", prior.get("started_ms", 0)
    ):
        raise Refused("scheduler.retry_snapshot")
    ctx.valid_until_ms = p.started_ms + FRESH_MS
    if prior.get("source", p.source) != p.source:
        raise Refused("scheduler.wrong_repository")
    if prior.get("generation", 0) + 1 != p.generation:
        raise Refused("scheduler.retry_snapshot")
    received = {r.pr for r in p.rows}
    sweep = msgspec.to_builtins(p.sweep) if p.sweep else None
    gaps = set(sweep["gaps"]) if sweep else set()
    prior_open = set(prior.get("prs", []))
    missing = prior_open - received - gaps
    if (
        len(received) != len(p.rows)
        or received & gaps
        or (missing and (not sweep or sweep["inventory"]))
    ):
        raise Refused("scheduler.incomplete_snapshot")
    changed = 0
    for row in p.rows:
        if row.generation != p.generation:
            raise Refused("scheduler.mixed_snapshot")
        old = ctx.get(f"scheduler/pr/{row.pr}")
        if not row.signals:
            raise Refused("scheduler.missing_signals")
        if (
            old
            and old.get("signals")
            and row.head == old["head"]
            and row.signals.mergeable == "UNKNOWN"
        ):
            state = msgspec.structs.replace(
                row.signals, mergeable=old["signals"]["mergeable"]
            )
            row = msgspec.structs.replace(row, signals=state)
        current = normalized(row)
        if old and {**old, "generation": p.generation} == current:
            continue
        if ctx.get(f"freeze-pr/{row.pr}") or any(
            ctx.get(f"freeze-issue/{n}")
            for n in set(row.issues) | set((old or {}).get("issues", []))
        ):
            if not sweep:
                raise Refused("handoff.frozen_subject")
            gaps.add(row.pr)
            sweep["issues"] = sorted(set(sweep["issues"]).union(row.issues))
            continue
        observe(ctx, row)
        wake(ctx, row.pr, old, current)
        changed += 1
    verified = received - gaps
    opened = (prior_open - verified) | {
        row.pr for row in p.rows if row.state == "open" and row.pr in verified
    }
    source = {
        "generation": p.generation,
        "source": p.source,
        "prs": sorted(opened),
        "started_ms": p.started_ms,
    }
    if sweep and (gaps or not sweep["inventory"]):
        sweep["gaps"] = sorted(gaps)
        # Only a complete open-list with verified links can refresh collision checks.
        if not sweep["inventory"]:
            source["started_ms"] = 0
        source.update(sweep=sweep, polled_ms=p.started_ms, checked=sorted(verified))
    result = {
        "generation": p.generation,
        "open": len(opened),
        "changed": changed,
        "gaps": sorted(gaps),
        "incomplete": "sweep" in source,
    }
    age = p.started_ms - prior.get("polled_ms", prior.get("started_ms", 0))
    if (
        prior
        and not changed
        and age < 30_000
        and prior.get("sweep") == source.get("sweep")
        and prior.get("checked") == source.get("checked")
    ):
        return {**result, "generation": prior["generation"]}
    ctx.put("scheduler/source", source)
    return result

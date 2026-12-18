"""Reservations are exclusive, including verified links and active stand-alone roots."""

from aos.core.api import Refused

from .access import active, check_controls, check_release, parents, subjects
from .admission import roots_for
from .evidence import live_prs, observation, outstanding, scope


def status(ctx, p):
    work = ctx.get("assignment/" + p.owner)
    if not work or ctx.actor.seat not in (
        p.owner,
        work["supervisor"],
        work["root"],
        "operator",
    ):
        raise Refused("scheduler.unknown_assignment")
    return work


def existing(ctx, p, *, owner=False, releasing=False):
    work = status(ctx, p)
    if work["request"] != p.request:
        raise Refused("scheduler.stale_request")
    if ctx.actor.seat != (p.owner if owner else work["supervisor"]):
        raise Refused("scheduler.wrong_actor")
    if work["phase"] != "released":
        if parents(ctx, p.owner, allow_lost=releasing) != (
            work["supervisor"],
            work["root"],
            work["lane"],
        ):
            raise Refused("scheduler.supervisor_changed")
        check_controls(ctx, work["issues"], work["prs"], work["lane"])
    return work


def save(ctx, work, old=None):
    """Update the complete scope and its reverse pointers in the same transaction."""
    owner, root = work["owner"], work["root"]
    marker = {"owner": owner, "root": root}
    released = work["phase"] == "released"
    prior = set(subjects(old["issues"], old["prs"])) if old else set()
    desired = set() if released else set(subjects(work["issues"], work["prs"]))
    if not released:
        if roots_for(ctx, work["issues"], work["prs"]) - {root}:
            raise Refused("scheduler.another_root")
        if any(outstanding(ctx, n) and ("pr", n) not in prior for n in work["prs"]):
            raise Refused("scheduler.landing_outstanding")
        check_controls(ctx, work["issues"], work["prs"], work["lane"], "launch", owner)
    if active(ctx, root)["role"] == "work-on-issue":
        slot = "scheduler/item/" + root
        if ctx.get(slot) not in (None, owner):
            raise Refused("scheduler.single_assignment")
        if released:
            ctx.delete(slot)
        elif not old:
            ctx.put(slot, owner)
    for kind, n in sorted(prior | desired):
        path = f"reservation/{kind}/{n}"
        actual = ctx.get(path)
        if (kind, n) in prior:
            if actual != marker:
                raise Refused("scheduler.reservation_changed")
            if (kind, n) not in desired:
                ctx.delete(path)
                if kind == "pr":
                    ctx.delete(f"scheduler/change/{n}")
                    ctx.delete(f"scheduler/change/{n}/progress")
        elif actual:
            raise Refused("scheduler.overlap")
        else:
            ctx.put(path, marker)
    if work == old:
        return work
    ctx.put("assignment/" + owner, work)
    from aos.plugins.inbox import refresh

    refresh(ctx, owner)
    for child in ctx.get("children/" + owner) or ():
        refresh(ctx, child)
    if work["phase"] == "dispatched" and ctx.actor.seat != owner:
        ctx.notify("seat/" + owner, "scheduler.assigned", "assignment/" + owner)
    return work


def reserve(ctx, p):
    supervisor, root, lane = parents(ctx, p.owner)
    if supervisor != ctx.actor.seat:
        raise Refused("scheduler.wrong_actor")
    if not (p.issues or p.prs):
        raise Refused("scheduler.empty_scope")
    issues, prs = scope(ctx, p.issues, p.prs)
    root_row = active(ctx, root)
    if root_row["role"] == "work-on-issue":
        allowed = {root_row.get("issue")}
        if root_row.get("pr"):
            allowed.update(observation(ctx, root_row["pr"])["issues"])
        if set(issues) - allowed or any(
            n != root_row.get("pr")
            and not allowed.intersection(observation(ctx, n)["issues"])
            for n in prs
        ):
            raise Refused("scheduler.outside_root")
    request = "scheduler/request/" + supervisor + "/" + p.request
    row = {
        "owner": p.owner,
        "root": root,
        "supervisor": supervisor,
        "lane": lane,
        "terminal": p.terminal,
        "phase": "reserved",
        "request": p.request,
        "issues": issues,
        "prs": prs,
    }
    old = ctx.get("assignment/" + p.owner)
    if old or ctx.get(request):
        if (
            not old
            or old["phase"] == "released"
            or old != {**row, "phase": old["phase"]}
        ):
            raise Refused("scheduler.request_conflict")
        return save(ctx, old, old)
    ctx.put(request, p.owner)
    return save(ctx, row)


def dispatch(ctx, p):
    old = existing(ctx, p)
    if old["phase"] == "released":
        raise Refused("scheduler.released")
    issues, _prs = scope(ctx, old["issues"], old["prs"])
    if issues != old["issues"]:
        raise Refused("scheduler.scope_changed")
    return save(ctx, {**old, "phase": "dispatched"}, old)


def promote(ctx, p):
    """Grant the landing terminal without transferring ownership or review evidence."""
    old = existing(ctx, p)
    if old["phase"] != "dispatched" or old["terminal"] not in ("build", "land"):
        raise Refused("scheduler.build_assignment_required")
    if sorted(p.prs) != old["prs"]:
        raise Refused("scheduler.scope_changed")
    issues, _ = scope(ctx, old["issues"], old["prs"])
    if issues != old["issues"]:
        raise Refused("scheduler.scope_changed")
    check_controls(ctx, issues, old["prs"], old["lane"], "merge", p.owner)
    return save(ctx, {**old, "terminal": "land"}, old)


def expand(ctx, p):
    old = existing(ctx, p)
    if old["phase"] == "released" or old["terminal"] == "review":
        raise Refused("scheduler.cannot_expand")
    requested = set(old["issues"]) | set(p.issues)
    live = live_prs(ctx, old)
    # A new issue may already have an open PR. Reserve the pair atomically,
    # avoiding a circular "link first" / "reserve first" refusal.
    for pr in set(p.prs) - live:
        links = set(observation(ctx, pr)["issues"])
        if not links.intersection(p.issues) or not links.issubset(requested):
            raise Refused("scheduler.branch_or_links_changed")
    issues, prs = scope(ctx, requested, live | set(p.prs))
    if (
        set(issues) - set(old["issues"])
        and active(ctx, old["root"])["role"] == "work-on-issue"
    ):
        raise Refused("scheduler.outside_root")
    return save(ctx, {**old, "issues": issues, "prs": prs}, old)


def bind(ctx, p):
    old = existing(ctx, p, owner=True)
    if old["phase"] != "dispatched":
        raise Refused("scheduler.not_dispatched")
    row = observation(ctx, p.pr)
    links = set(row["issues"])
    if row["branch"] != p.branch or set(p.issues) - links:
        raise Refused("scheduler.branch_or_links_changed")
    if p.pr not in old["prs"] and not links.intersection(old["issues"]):
        raise Refused("scheduler.unrelated_pr")
    issues, prs = scope(ctx, old["issues"], live_prs(ctx, old) | {p.pr})
    if old["terminal"] == "review" and (
        set(issues) - set(old["issues"]) or p.pr not in old["prs"]
    ):
        raise Refused("scheduler.review_only")
    if (
        set(issues) - set(old["issues"])
        and active(ctx, old["root"])["role"] == "work-on-issue"
    ):
        raise Refused("scheduler.outside_root")
    return save(ctx, {**old, "issues": issues, "prs": prs}, old)


def release(ctx, p):
    old = existing(ctx, p, releasing=True)
    if old["phase"] == "released":
        return old
    check_release(ctx, p.owner)
    return save(ctx, {**old, "phase": "released"}, old)

"""An admission answer is advisory. The seat or reservation writer checks again."""

from aos.core.api import Refused

from .access import active, check_controls, subjects
from .evidence import fresh, observation, outstanding


def expand_links(ctx, issues, prs):
    if issues or prs:
        fresh(ctx)
    links = set(issues)
    for pr in prs:
        row = observation(ctx, pr)
        if row["state"] != "open":
            raise Refused("scheduler.not_open")
        links.update(row["issues"])
    if links:
        fresh(ctx, issues=links)
    if len(links) > 64:
        raise Refused("scheduler.scope_too_large")
    return sorted(links)


def roots_for(ctx, issues, prs):
    hits = set()
    for sid in ctx.get("fleet/roots") or ():
        row = ctx.get("seat/" + sid)
        if not row or not row["active"]:
            raise Refused("scheduler.stale_root")
        if (
            row["role"] != "work-on-issue"
            or row.get("issue") in issues
            or row.get("pr") in prs
        ):
            hits.add(sid)
        elif row.get("pr"):
            source = observation(ctx, row["pr"])
            if set(source["issues"]).intersection(issues):
                hits.add(sid)
    for kind, number in subjects(issues, prs):
        entry = ctx.get(f"reservation/{kind}/{number}")
        if entry:
            hits.add(entry["root"])
    return hits


def check_root(ctx, *, issue=None, pr=None):
    if issue is None and pr is None:
        raise Refused("scheduler.empty_scope")
    prs = [pr] if pr else []
    issues = expand_links(ctx, [issue] if issue else [], prs)
    check_controls(ctx, issues, prs)
    if roots_for(ctx, issues, prs) or (pr and outstanding(ctx, pr)):
        raise Refused("scheduler.root_overlap")


def route(ctx, kind, issues, prs):
    if kind == "status":
        return {"action": "status", "root": None}
    if (kind == "item" and not (issues or prs)) or (kind == "merge" and len(prs) != 1):
        raise Refused("scheduler.invalid_admission")
    if kind in ("director", "queue") and (issues or prs):
        raise Refused("scheduler.unscoped_root_required")
    linked = expand_links(ctx, issues, prs)
    check_controls(ctx, linked, prs, action="merge" if kind == "merge" else "launch")
    hits = roots_for(ctx, linked, prs)
    if len(hits) > 1 or (kind in ("director", "queue") and ctx.get("fleet/roots")):
        return {"action": "stop", "root": None}
    if hits:
        root = hits.pop()
        row = active(ctx, root)
        return {
            "action": "refer" if row["role"] == "director" else "back",
            "root": root,
        }
    if kind == "merge":
        busy = (ctx.get("landing/lease") or {}).get("pr") or outstanding(ctx, prs[0])
        if not busy:
            for issue in linked:
                if any(
                    outstanding(ctx, n)
                    for n in ctx.get(f"scheduler/linked/{issue}") or ()
                ):
                    busy = True
                    break
        return {"action": "stop" if busy else "merge", "root": None}
    return {"action": "start", "root": None}


def admit(ctx, p):
    return route(ctx, p.kind, p.issues, p.prs)


def refer(ctx, p):
    choice = route(ctx, "item", p.issues, p.prs)
    if choice["action"] != "refer":
        raise Refused("scheduler.no_director")
    key = "referral/" + p.request
    row = {
        "request": p.request,
        "root": choice["root"],
        "reference": p.reference,
        "issues": sorted(set(p.issues)),
        "prs": sorted(set(p.prs)),
        "received": False,
    }
    old = ctx.get(key)
    if old:
        if old != {**row, "received": old["received"]}:
            raise Refused("scheduler.request_conflict")
        return old
    ctx.put(key, row)
    ctx.notify("seat/" + row["root"], "scheduler.referred", key)
    return row


def receive(ctx, p):
    key = "referral/" + p.request
    row = ctx.get(key)
    if not row or ctx.actor.seat != row["root"]:
        raise Refused("scheduler.wrong_root")
    if not row["received"]:
        row["received"] = True
        ctx.put(key, row)
    return row

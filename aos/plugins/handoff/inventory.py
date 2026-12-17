"""Current obligations of an affected subtree, independent of event retention."""

from aos.core.api import Refused
from aos.core.registry import digest

from ..inbox import selectors


def members(ctx, root):
    stack = [root]
    rows = {}
    while stack:
        seat = stack.pop()
        row = ctx.get("seat/" + seat)
        if not row or seat in rows:
            raise Refused("handoff.broken_membership")
        rows[seat] = row
        stack.extend(ctx.get("children/" + seat) or ())
    return rows


def subjects(ctx, rows):
    scopes = set()
    for seat, row in rows.items():
        scopes.update(selectors(ctx, seat))
    # Standalone fixtures can have a plan without a reservation.
    for key, row in ctx.scan("review/").items():
        if (
            row.get("owner") in rows
            or row.get("implementer") in rows
            or set(row.get("bindings", {})).intersection(rows)
        ):
            scopes.add("pr/" + key.split("/")[1])
    return scopes


def lease_active(ctx, rows, scopes):
    lease = ctx.get("landing/lease") or {}
    return bool(
        lease.get("pr")
        and (
            lease.get("merger") in rows
            or lease.get("root") in rows
            or f"pr/{lease['pr']}" in scopes
        )
    )


def snapshot(ctx, rows):
    scopes = subjects(ctx, rows)
    keys = set()
    for seat in rows:
        keys.update(("seat/" + seat, "assignment/" + seat, "children/" + seat))
        keys.update(ctx.scan("inbox-to/" + seat + "/"))
        for decision in ctx.get("decisions/open/" + seat) or {}:
            keys.add("decision/" + decision)
    for key in ctx.scan("control/"):
        scope = key.removeprefix("control/")
        if scope in scopes or scope.rpartition("/")[0] in scopes:
            keys.add(key)
    if any(row["role"] == "director" for row in rows.values()):
        from ..board.lifecycle import transition_key

        # The same seat may inherit a close retry once the effect is settled.
        transition = transition_key(ctx)
        if transition:
            keys.add(transition)
    for key, row in ctx.scan("board/").items():
        if "lane/" + str(row.get("lane")) in scopes and not row.get("read"):
            keys.add(key)
    blocked = lease_active(ctx, rows, scopes)
    for scope in scopes:
        if scope.startswith("pr/"):
            keys.update(("review/" + scope[3:], "landing/" + scope))
        for effect in ctx.get("effects/" + scope) or {}:
            keys.add("effect/" + effect)
            blocked = True
    revisions = {
        key: ctx.revision(key) for key in sorted(keys) if ctx.get(key) is not None
    }
    return digest(revisions), list(revisions), blocked

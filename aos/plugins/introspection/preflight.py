"""Advisory checks use the same guard functions as protected operations."""

from aos.core.api import Refused
from aos.core.identity import check_frozen, selectors
from aos.plugins.controls import check_scopes


def inspect(ctx, pr, issue, actions):
    scopes = {"fleet"}
    if ctx.seat:
        scopes.update(selectors(ctx, ctx.actor.seat))
        if pr or issue:
            scopes = {s for s in scopes if not s.startswith(("pr/", "issue/"))}
    if pr:
        scopes.add(f"pr/{pr}")
    if issue:
        scopes.add(f"issue/{issue}")
    for name in list(scopes):
        if name.startswith("pr/"):
            record = ctx.get("scheduler/" + name) or {}
            scopes.update(f"issue/{n}" for n in record.get("issues", ()))

    blocked = {}
    for name in sorted(scopes):
        kind = name.partition("/")[0]
        try:
            if kind == "seat":
                check_frozen(ctx, ctx.actor.seat)
            if kind in {"pr", "issue", "lane"} and ctx.get("freeze-" + name):
                raise Refused("handoff.frozen")
            if kind in {"pr", "issue"}:
                owner = (ctx.get("reservation/" + name) or {}).get("owner")
                check_frozen(ctx, owner)
        except Refused as exc:
            blocked[name] = [str(exc)]
            continue
        for action in actions:
            try:
                check_scopes(ctx, {name}, action)
            except Refused:
                blocked.setdefault(name, []).append(action)
                if action == "all":
                    break
    return {"clear": not blocked, "blocked": blocked, "advisory": True}

"""Page current state without keeping a permanent list of retired subjects."""

from aos.core.api import Operation, Refused, Resource, Wire

from .rules import landed, retired

WINDOW_MS = 24 * 3600 * 1000
PAGE = 32


class Cursors(Wire):
    seats: Resource | None = None
    prs: Resource | None = None


class Sweep(Wire):
    cursors: Cursors
    changed: int
    deferred: int


def eligible(ctx, kind, row):
    if kind == "prs":
        return (
            row.get("phase") == "landed"
            and 0 < row.get("landed_ms", 0) <= ctx.now_ms - WINDOW_MS
        )
    if row.get("active") or row.get("lost"):
        return False
    receiver = ctx.get("execution/" + row["execution"]) or {}
    return 0 < receiver.get("ended_ms", 0) <= ctx.now_ms - WINDOW_MS


def sweep(ctx, p):
    if not ctx.provider:
        raise Refused("provider_required")
    cursors = {}
    changed = deferred = 0
    for kind, prefix in (("seats", "seat/"), ("prs", "landing/pr/")):
        after = getattr(p, kind)
        keys = ctx.candidates(prefix, after or "", PAGE)
        cursors[kind] = keys[-1] if len(keys) == PAGE else None
        for key in keys:
            if not eligible(ctx, kind, ctx.get(key)):
                continue
            changes = {}
            name = key[len(prefix) :]
            try:
                if kind == "seats":
                    retired(ctx, name, changes)
                else:
                    landed(ctx, int(name), changes)
                if any(ctx.pending(k) for k in changes):
                    raise Refused("retention.pending")
            except Refused:
                deferred += 1
                continue
            if not changes:
                continue
            for resource, value in changes.items():
                if value is None:
                    ctx.delete(resource)
                else:
                    ctx.put(resource, value)
            changed += 1
            # Avoid holding a writer for several large review rosters.
            if kind == "prs" or changed >= 8:
                cursors[kind] = key if key != keys[-1] or len(keys) == PAGE else None
                break
    return {"cursors": cursors, "changed": changed, "deferred": deferred}


operation = Operation(
    "retention.sweep",
    Cursors,
    sweep,
    ("operator",),
    "retention.state.compacted",
    Sweep,
    internal=True,
    replay="resource",
)


def callback():
    # A restart simply revisits the first page. No correctness depends on a cursor.
    cursors = {}

    def tick(authority):
        result = authority.provider_call("retention.sweep", cursors)
        if not result.exit_code:
            cursors.update(result.data["cursors"])
        return result

    return tick

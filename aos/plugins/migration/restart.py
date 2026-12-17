"""Carry only constraints from ended executions into a fresh paused authority."""

from aos.core.registry import digest

from .snapshot import require


def active_ids(data):
    return {sid for sid, row in data["seats"].items() if row["status"] == "active"}


def addresses(run):
    if thread := run.get("thread"):
        yield "t3:" + thread
    if native := run.get("codexThread"):
        yield "codex:" + native
    if run.get("harness") in ("claude", "codex") and run.get("session"):
        yield run["harness"] + ":" + run["session"]


def fence_history(ctx, snapshot):
    """Fence every past ID and route before registering a single successor.

    Several sessions may have shared an address. Keep one negative claim
    per address and no old session metadata. Active IDs were fenced by renew.
    """
    stopped = {"active": False, "evidence": digest(snapshot.digest)}
    for sid, row in snapshot.fleet["seats"].items():
        if row["status"] == "completed":
            ctx.put("retired-id/" + sid, True)
        for run in row["executions"]:
            execution = run["id"]
            if run.get("ended"):
                key = "execution/" + execution
                require(not ctx.get(key), "duplicate_execution")
                ctx.put(key, dict(stopped, seat=sid, migration_fence=True))
            for address in addresses(run):
                key = "route/" + digest(address)
                current = ctx.get(key)
                if current is None:
                    ctx.put(key, dict(stopped, seat=sid, execution=execution))
                else:
                    require(current.get("active") is False, "duplicate_route")

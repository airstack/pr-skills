"""Pinned landing requests on the optional shared planning board."""

from shlex import join

from aos.forge import ForgeError

from . import board
from .context import actor

METHODS = ("merge", "squash", "rebase")


def intent(pr, method):
    return {
        "pr": pr.number,
        "repo": pr.repository.name,
        "target": pr.target,
        "head": pr.head,
        "method": method,
    }


def command(record):
    return join(
        [
            "aos",
            "pr",
            "merge",
            str(record["pr"]),
            "--repo",
            record["repo"],
            "--target",
            record["target"],
            "--head",
            record["head"],
            "--method",
            record["method"],
        ]
    )


def plan(api):
    shared = board.snapshot(api)
    if not shared["configured"] and not shared["records"]:
        return {"rows": [], "complete": True, "warnings": shared["warnings"]}
    from . import report

    try:
        return report.snapshot(api, fleet=True, refresh=True)
    except ForgeError as exc:
        return {
            "rows": [],
            "complete": False,
            "warnings": [str(exc), *shared["warnings"]],
        }


def executor(row):
    name = row.get("assignments", {}).get("landing")
    if name and name != "unknown" and row.get("availability", {}).get(name) != "ended":
        return name


def select(plan):
    name = actor().get("agent")
    if not name or not plan["complete"]:
        return None
    for row in plan["rows"]:
        request = row.get("queue")
        if (
            row["position"] == 1
            and request
            and request["pr"] == row["pr"]
            and request["auto"]
            and request["method"] in METHODS
            and request.get("owner") == name == executor(row)
        ):
            return request


def order(row):
    if row.get("held"):
        yield "Landing paused. Contact the person who set the hold."
    if row.get("draining") and not row.get("queue"):
        yield "Draining. Only existing requests should land."
    if row.get("deferred"):
        yield "Landing deferred"
    if row.get("depends"):
        yield f"Waiting for {row['depends']}"
    if row.get("conflict"):
        yield "Merge conflict"
    if (position := row.get("position")) and position > 1:
        yield f"Queue position {position}. Going ahead may invalidate earlier integration runs."


def _record(api, fields, warnings):
    saved = board.append(api, fields)
    warnings.extend(saved["warnings"])
    if saved["recorded"]:
        # Concurrent appends can both reach the forge. Only replay decides which won.
        fresh = board.snapshot(api, include_local=False)
        warnings.extend(fresh["warnings"])
        row = saved["handoff"]
        latest = next(
            (r for r in reversed(fresh["records"]) if r["subject"] == row["subject"]),
            None,
        )
        return fresh["complete"] and latest == row
    return False


def enqueue(api, fields, row, auto, warnings):
    owner = executor(row) if auto and not row.get("draining") else None
    if auto and not owner:
        warnings.append(
            "No landing executor available. Requester must resubmit when ready."
        )
    saved = _record(
        api, dict(action="queue", **fields, auto=bool(owner), owner=owner), warnings
    )
    if not saved:
        warnings.append("Not queued. Watch and resubmit manually.")
    return {
        "queued": saved,
        "automatic": saved and bool(owner),
        "executor": (saved and owner) or actor().get("agent", "requester"),
        "retry": command(fields),
    }


def consume(api, request, warnings):
    """Retire before calling merge, including when a response may be lost."""
    return _record(
        api,
        {"action": "dequeue", "pr": request["pr"], "prior": request["id"]},
        warnings,
    )

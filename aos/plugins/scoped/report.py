"""Discover durable work before looking at delivery receipts."""

from time import time

import click

from aos.forge import ForgeError

from . import mail, report_cache, scheduler
from .context import actor, forge
from .runtime import action


def snapshot(api, *, pr=None, lane=None, fleet=False, observer=None, refresh=False):
    now = int(time())
    data = report_cache.collect(api, refresh=refresh)
    board = data["board"]
    latest = scheduler.current(board["records"])
    merged = data["merged"]
    work = scheduler.schedule(
        [*data["rows"], *({"pr": n, "merged": True} for n in merged)], latest, now=now
    )
    rows = [
        r
        for r in work
        if (pr is None or r["pr"] == pr) and (not lane or r["lane"] == lane)
    ]
    attention = mail.attention(api, observer)
    personal = observer and not (pr or lane or fleet)
    deadlines = []
    for row in rows:
        if row["next_at"]:
            deadlines.append(row["next_at"])
        for item in row["attention"]:
            if personal and item.get("recipient") not in (observer, None):
                continue
            if item["priority"] < 2 or item.get("deferred_until"):
                attention.append({"pr": row["pr"], **item})
    if pr and not rows and data["complete"]:
        try:
            item = api.pull(pr)
            if item.merged_at or item.state == "closed":
                status = "merged" if item.merged_at else "closed"
                if item.merged_at and pr not in merged:
                    merged.append(pr)
                attention.append(
                    {
                        "id": f"closed:{pr}:{item.head}",
                        "priority": 1,
                        "summary": f"#{pr} {status}",
                        "next": "No further wait needed.",
                    }
                )
            else:
                data["warnings"].append(
                    "PR opened since last observation. Refresh with aos report --pr "
                    + str(pr)
                )
                data["complete"] = False
        except ForgeError:
            data["warnings"].append(f"Cannot confirm status for #{pr}.")
            data["complete"] = False
    plans = []
    linked = {i for r in work for i in r.get("issues", ())}
    for r in latest:
        if pr and r.get("pr") != pr or lane and r.get("lane") != lane:
            continue
        if (
            r["scope"] == "issues"
            and r["action"] in ("group", "plan")
            and not linked.intersection(r["issues"])
        ):
            plans.append(r)
        if r["action"] in ("pause", "drain", "hold") and not rows:
            due = r.get("review_at", r["until"])
            attention.append(
                {
                    "id": r["id"],
                    "priority": 0,
                    "summary": f"{r['action']} by {r['setter']} · review at {due}",
                    "next": "Review with the initiating user.",
                }
            )
    if (not data["complete"] and not data.get("refreshing")) or board.get("conflicts"):
        attention.append(
            {
                "id": "coverage",
                "priority": 0,
                "summary": "Incomplete observations or conflicting decisions",
                "next": "aos report --fleet",
            }
        )
    return {
        **data,
        "rows": rows,
        "attention": sorted(attention, key=lambda a: a["priority"]),
        "plans": plans,
        "next_at": min(deadlines, default=None),
        "coverage": "On demand. No independent monitor confirmed.",
    }


def _view(pr=None, lane=None, fleet=False, kind=None):
    if sum(bool(x) for x in (pr, lane, fleet)) > 1:
        raise click.UsageError("Choose one of --pr, --lane or --fleet.")
    data = snapshot(
        forge(),
        pr=pr,
        lane=lane,
        fleet=fleet,
        observer=actor().get("agent"),
        refresh=True,
    )
    if click.get_current_context().find_root().params.get("json_output"):
        return data
    rows = []
    for row in data["rows"]:
        if kind == "reviews" and row["signoff"] and not row.get("active"):
            continue
        if kind == "landing" and row["draft"] and not row.get("queue"):
            continue
        rows.append(
            {
                k: row[k]
                for k in (
                    "pr",
                    "title",
                    "lane",
                    "owner",
                    "age",
                    "tests",
                    "openings",
                    "signoff",
                    "position",
                    "queue_position",
                    "concerns",
                )
                if row.get(k) is not None
            }
            | {
                "head": row["head"][:12],
                "rounds": len(row.get("rounds", ())),
                "status": [a["summary"] for a in row["attention"]]
                or ["draft" if row["draft"] else "waiting"],
            }
        )
    return {
        "attention": data["attention"],
        "work": rows,
        "plans": data["plans"],
        "coverage": data["coverage"],
        "warnings": data["warnings"],
        "conflicts": data["board"]["conflicts"],
    }


@action("report", write=False)
@click.option("--pr", type=click.IntRange(1))
@click.option("--lane")
@click.option("--fleet", is_flag=True)
def report(pr, lane, fleet):
    """Show outstanding decisions, including work whose notification was lost."""
    return _view(pr, lane, fleet)


@action("board.reviews", write=False)
@click.option("--lane")
def reviews(lane):
    """Inspect remaining review openings and assignment advice."""
    return _view(lane=lane, fleet=not lane, kind="reviews")


@action("board.landing", write=False)
@click.option("--lane")
def landing(lane):
    """Inspect the landing order, holds and dependencies."""
    return _view(lane=lane, fleet=not lane, kind="landing")


ACTIONS = (report, reviews, landing)

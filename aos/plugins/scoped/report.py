"""Discover durable work before looking at delivery receipts."""

from time import time

import click

from aos.forge import ForgeError

from . import mail, report_cache, scheduler
from .context import actor, forge
from .runtime import action


def _planning_notice(record, subject, now):
    due = record["until"]
    owner = record["owner"]
    if record["action"] == "ruling":
        topic = record["topic"]
        if "decision" in record or now >= due:
            outcome = record.get("decision", record["default"])
            summary = f"{topic} · {outcome}"
            step = "Apply this ruling to affected work."
        else:
            summary = f"{topic} · awaiting {owner}"
            step = f"Default {record['default']} at {due}"
    else:
        summary = f"{record['role']} {owner} · progress due {due}"
        step = (
            "Check progress before reassigning."
            if now >= due
            else "Start the assigned work."
        )
    return {
        "id": f"{record['id']}:{'due' if now >= due else 'new'}",
        "priority": 0 if now >= due and record["action"] != "ruling" else 1,
        "summary": f"{subject} · {summary}",
        "next": step,
        "recipient": owner,
    }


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
    lanes = {n: r["lane"] for r in latest if r.get("lane") for n in r.get("issues", ())}
    inactive = linked.union(data.get("closed_issues", ()))
    for r in latest:
        if (
            not pr
            and r["scope"] != "pr"
            and r["action"] in ("assign", "handoff", "ruling")
        ):
            if r["scope"] == "issues":
                pending = [
                    n
                    for n in r["issues"]
                    if n not in inactive and (not lane or lanes.get(n) == lane)
                ]
                if not pending:
                    continue
                subject = ", ".join(f"#{n}" for n in pending)
            elif r["scope"] == "lane":
                if (
                    lane
                    and lane != r["lane"]
                    or any(row["lane"] == r["lane"] for row in work)
                ):
                    continue
                subject = r["lane"]
            else:
                if rows:
                    continue
                subject = "fleet"
            if (
                personal
                and observer != r["owner"]
                and not (now >= r["until"] and observer == r.get("setter"))
            ):
                continue
            attention.append(_planning_notice(r, subject, now))
            if now < r["until"] and "decision" not in r:
                deadlines.append(r["until"])
            continue
        if pr and r.get("pr") != pr or lane and r.get("lane") != lane:
            continue
        if r["scope"] == "issues" and r["action"] in ("group", "plan"):
            outstanding = [n for n in r["issues"] if n not in inactive]
            if outstanding:
                plans.append({**r, "issues": outstanding})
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


def _review_evidence(row):
    evidence = {"aos_signoff": row["signoff"]}
    for key, label in (
        ("native_approvals", "GitHub approvals recorded on head"),
        ("head_review_comments", "GitHub COMMENTED on head (unverified)"),
        ("discussion_comments", "PR comments (head and verdict unverified)"),
    ):
        links = row.get(key)
        if links:
            evidence[label] = f"{len(links)} · latest {links[-1]}"
    if not row["complete"]:
        evidence["coverage"] = "partial"
    return evidence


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
                    "position",
                    "queue_position",
                    "concerns",
                )
                if row.get(k) is not None
            }
            | {
                "head": row["head"][:12],
                **_review_evidence(row),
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

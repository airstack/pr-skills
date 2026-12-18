"""Reduce forge changes to bounded hints. Only domain checks can approve work."""

from aos.core.registry import digest

from .contracts import Signals

# Ask for just the tail of discussions. Counts catch appends and deletions,
# while the timestamp and ID cover same-size replacement and recent edits.
FIELDS = """
mergeable reviewDecision
commits(last:1) { nodes { commit { oid statusCheckRollup { state } } } }
comments(last:10) { totalCount nodes { id updatedAt } }
reviews(last:10) { totalCount nodes { id updatedAt state } }
labels(first:100) { totalCount nodes { name } }
reviewThreads(first:100) {
  totalCount nodes { id isResolved } pageInfo { hasNextPage endCursor }
}
"""
THREADS = """
query($owner:String!, $name:String!, $number:Int!, $cursor:String!) {
  repository(owner:$owner,name:$name) {
    nameWithOwner
    pullRequest(number:$number) {
      number headRefOid
      reviewThreads(first:100, after:$cursor) {
        totalCount nodes { id isResolved } pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


def count(connection):
    n = connection["totalCount"]
    if type(n) is not int or n < 0 or not isinstance(connection["nodes"], list):
        raise OSError("invalid review page")
    return n


def threads(node, fetch, progress=None):
    page = node["reviewThreads"]
    total = count(page)
    cursors = set()
    ids = {}
    first = (
        digest([node["number"], node["headRefOid"], page])
        if progress is not None and page["pageInfo"]["hasNextPage"]
        else None
    )
    resume = progress and progress.get("first") == first
    if resume:
        ids.update(progress["threads"])
        page = {
            "totalCount": total,
            "nodes": [],
            "pageInfo": {"hasNextPage": True, "endCursor": progress["cursor"]},
        }
    for _ in range(10):
        if count(page) != total:
            raise OSError("review thread count changed")
        for thread in page["nodes"]:
            key = thread["id"]
            if (
                not isinstance(key, str)
                or not key
                or key in ids
                or type(thread["isResolved"]) is not bool
            ):
                raise OSError("invalid review thread")
            ids[key] = thread["isResolved"]
            if len(ids) > 1000:
                raise OSError("review thread limit exceeded")
        info = page["pageInfo"]
        if info["hasNextPage"] is False:
            if len(ids) != total:
                raise OSError("incomplete review threads")
            return sorted(k for k, done in ids.items() if not done)
        cursor = info["endCursor"]
        if (
            info["hasNextPage"] is not True
            or not isinstance(cursor, str)
            or not cursor
            or cursor in cursors
        ):
            raise OSError("invalid review thread cursor")
        cursors.add(cursor)
        if progress is not None:
            progress.update(
                pr=node["number"], first=first, cursor=cursor, threads=ids.copy()
            )
        next_pr = fetch(THREADS, number=node["number"], cursor=cursor)["pullRequest"]
        if (next_pr["number"], next_pr["headRefOid"]) != (
            node["number"],
            node["headRefOid"],
        ):
            raise OSError("review head changed while paging")
        page = next_pr["reviewThreads"]
    raise OSError("review thread page budget exceeded")


def tail(connection, *, reviews=False):
    total = count(connection)
    keys = ("id", "updatedAt", "state") if reviews else ("id", "updatedAt")
    rows = [[node[k] for k in keys] for node in connection["nodes"]]
    if (
        len(rows) != min(total, 10)
        or any(not isinstance(value, str) or not value for row in rows for value in row)
        or len({r[0] for r in rows}) != len(rows)
    ):
        raise OSError("incomplete review evidence")
    return [total, rows]


def extract(node, fetch, *, progress=None):
    commits = node["commits"]["nodes"]
    if len(commits) != 1 or commits[0]["commit"]["oid"] != node["headRefOid"]:
        raise OSError("inconsistent CI head")
    ci = commits[0]["commit"]["statusCheckRollup"]
    if ci is not None and not isinstance(ci["state"], str):
        raise OSError("invalid CI state")
    labels = node["labels"]
    if count(labels) != len(labels["nodes"]):
        raise OSError("incomplete label evidence")
    names = [label["name"] for label in labels["nodes"]]
    if any(not isinstance(name, str) or not name for name in names):
        raise OSError("invalid PR label")
    signoff = "ci-signoff" in names
    discussion = digest(
        [
            tail(node["comments"]),
            tail(node["reviews"], reviews=True),
            threads(node, fetch, progress),
        ]
    )
    return Signals(
        ci=ci["state"] if ci is not None else None,
        mergeable=node["mergeable"],
        decision=node["reviewDecision"],
        signoff=signoff,
        discussion=discussion,
    )


def wake(ctx, pr, old, current):
    if not old:
        return
    reason = "pr.links"
    if old["state"] != current["state"]:
        reason = "pr.state"
    elif old["head"] != current["head"]:
        reason = "pr.head"
    elif old.get("issues") != current.get("issues"):
        reason = "pr.links"
    elif current.get("signals") and old.get("signals"):
        before = old["signals"]
        after = current["signals"]
        if any(before[k] != after[k] for k in ("discussion", "decision")):
            reason = "pr.review"
        elif any(before[k] != after[k] for k in ("ci", "signoff")):
            reason = "pr.ci"
        elif before["mergeable"] != after["mergeable"]:
            reason = "pr.mergeability"
    notify(ctx, pr, reason)


def notify(ctx, pr, reason, *, owner=None):
    """Coalesce local confirmations and forge observations on the same PR."""
    responsible = ctx.get(f"reservation/pr/{pr}")
    if not responsible:
        return
    assignment = ctx.get("assignment/" + responsible["owner"])
    if not assignment or assignment["phase"] != "dispatched":
        return
    if owner is not None and assignment["owner"] != owner:
        return
    seats = {assignment["owner"]}
    routine = reason in {"pr.review", "pr.ci", "pr.mergeability", "pr.signoff"}
    # Enqueue wakes the root. Coordinators still need their own notification.
    subject = f"scheduler/change/{pr}"
    if (
        routine
        and assignment["supervisor"] == assignment["root"]
        and assignment["terminal"] == "land"
        and (ctx.get("seat/" + assignment["owner"]) or {}).get("active")
        and (ctx.get(f"landing/pr/{pr}") or {}).get("phase") != "queued"
    ):
        # A newer signal replaces every recipient of its subject. Preserve any
        # unread supervisor wake for a head, link or state change.
        subject += "/progress"
    else:
        seats.add(assignment["supervisor"])
    lease = ctx.get("landing/lease") or {}
    if (
        lease.get("phase") == "claimed"
        and lease.get("pr") == pr
        and lease.get("expires_ms", 0) > ctx.now_ms
        and lease.get("merger")
    ):
        merger = ctx.get("seat/" + lease["merger"]) or {}
        if merger.get("active") and merger.get("execution") == lease["execution"]:
            until = lease["expires_ms"]
            ctx.valid_until_ms = min(ctx.valid_until_ms or until, until)
            seats.add(lease["merger"])
    for seat in seats:
        ctx.notify("seat/" + seat, reason, subject)

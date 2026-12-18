"""Grouped observations of open pull requests for scoped report and watch.

One GraphQL request reads one page of at most ``SIZE`` open PRs with their
comments, reviews, paths, labels and hosted check rollup. Lists too large for
that request come from REST, one request per 100 items. Nothing here mutates
GitHub. ``complete`` is False on a row or on the whole collection when a read
was partial, so callers never see a silent gap.
"""

from dataclasses import asdict
from datetime import datetime

from .transport import Collection, ForgeError

SIZE = 10  # PRs per request
PAGES = 100  # at most SIZE * PAGES open PRs per observation
_BAD = (KeyError, TypeError, AttributeError, ValueError)
_COPIES = {"RENAMED", "COPIED"}  # GraphQL names no previous path for these
_TESTS = {
    "SUCCESS": "passed",
    "FAILURE": "failed",
    "ERROR": "failed",
    "PENDING": "pending",
    "EXPECTED": "pending",
}

QUERY = """query PrBoard($owner: String!, $name: String!, $size: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: $size, after: $after,
                 orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number url title body isDraft updatedAt mergeable
        headRefName headRefOid baseRefName baseRefOid changedFiles
        author { login }
        labels(first: 100) { nodes { name } pageInfo { hasNextPage } }
        comments(first: 50) {
          nodes { databaseId author { login } url body createdAt updatedAt }
          pageInfo { hasNextPage }
        }
        reviews(first: 50) {
          nodes { databaseId author { login } url body submittedAt state commit { oid } }
          pageInfo { hasNextPage }
        }
        files(first: 100) { nodes { path changeType } pageInfo { hasNextPage } }
        commits(last: 1) { nodes { commit { oid statusCheckRollup { state } } } }
      }
    }
  }
}"""


def _login(row):
    return (row.get("author") or {}).get("login")


def _epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


def _nodes(connection, convert):
    """Return converted items and whether every node was read."""
    items = []
    complete = connection["pageInfo"]["hasNextPage"] is False
    for node in connection["nodes"]:
        try:
            items.append(convert(node))
        except _BAD:
            complete = False
    return items, complete


def _comment(node):
    if not isinstance(node["databaseId"], int):
        raise TypeError("comment id")
    return {
        "id": node["databaseId"],
        "author": _login(node),
        "url": node["url"],
        "body": node["body"] or "",
        "updated": node["updatedAt"],
        "created": node.get("createdAt"),
    }


def _review(node):
    row = _comment({**node, "updatedAt": node["submittedAt"]})
    row["head"] = (node.get("commit") or {}).get("oid") or ""
    row["state"] = node["state"]
    return row


def _rest(rows):
    """Convert a forge Collection of Comment or Review to row dicts."""
    return [asdict(item) for item in rows.items], rows.complete


def _paths(api, number, files, changed):
    """GraphQL names no previous path for renames, so REST supplies those."""
    try:
        nodes = [node["path"] for node in files["nodes"]]
        exact = files["pageInfo"]["hasNextPage"] is False
        exact = exact and not any(n["changeType"] in _COPIES for n in files["nodes"])
    except _BAD:
        nodes, exact = [], False
    if exact:
        return nodes, len(nodes) == changed
    try:
        rows = api.client.pages("paths", f"pulls/{number}/files")
        found = [row["filename"] for row in rows.items]
        found += [
            row["previous_filename"]
            for row in rows.items
            if isinstance(row.get("previous_filename"), str)
        ]
        ok = rows.complete and len(rows.items) == changed
    except (ForgeError, *_BAD):
        found, ok = [], False
    # GitHub truncates the files list at 3000. Keep what either source read.
    return list(dict.fromkeys(found if ok else nodes + found)), ok


def _labels(api, number, labels):
    try:
        names, ok = _nodes(labels, lambda node: node["name"])
        if ok:
            return names, True
    except _BAD:
        pass
    try:
        rows = api.client.pages("labels", f"issues/{number}/labels")
        return [row["name"] for row in rows.items], rows.complete
    except (ForgeError, *_BAD):
        return [], False


def _tests(node):
    head = node["headRefOid"]
    nodes = node["commits"]["nodes"]
    if len(nodes) != 1 or nodes[0]["commit"]["oid"] != head:
        return "unknown"
    rollup = nodes[0]["commit"]["statusCheckRollup"]
    if rollup is None:
        return "missing"
    return _TESTS.get(rollup["state"], "unknown")


def _list(api, number, connection, convert, fallback):
    try:
        items, ok = _nodes(connection, convert)
        if ok:
            return items, True
    except _BAD:
        pass
    try:
        return _rest(fallback(number))
    except (ForgeError, *_BAD):
        return [], False


def _row(api, node):
    number = node["number"]
    mergeable = node["mergeable"]
    comments, c_ok = _list(api, number, node["comments"], _comment, api.comments)
    reviews, r_ok = _list(api, number, node["reviews"], _review, api.reviews)
    paths, p_ok = _paths(api, number, node["files"], node["changedFiles"])
    labels, l_ok = _labels(api, number, node["labels"])
    return {
        "pr": number,
        "head": node["headRefOid"],
        "base": node["baseRefOid"],
        "target": node["baseRefName"],
        "branch": node["headRefName"],
        "title": node["title"] or "",
        "draft": bool(node["isDraft"]),
        "body": node["body"] or "",
        "labels": labels,
        "author": _login(node) or "",
        "url": node["url"],
        "updated": _epoch(node["updatedAt"]),
        "conflict": mergeable == "CONFLICTING",
        "paths": paths,
        "comments": comments,
        "reviews": reviews,
        "tests": _tests(node),
        # UNKNOWN: GitHub has not computed mergeability yet. conflict is then False.
        "complete": c_ok and r_ok and p_ok and l_ok and mergeable != "UNKNOWN",
    }


def _page(api, owner, name, size, after):
    result = api.client.request(
        "monitor",
        "/graphql",
        method="POST",
        data={
            "query": QUERY,
            "variables": {"owner": owner, "name": name, "size": size, "after": after},
        },
    )
    page = result["data"]["repository"]["pullRequests"]
    if not isinstance(page["nodes"], list):
        raise TypeError("nodes")
    return page


def observe(api, *, size: int = SIZE, pages: int = PAGES) -> Collection[dict]:
    """Observe every open PR. The collection is incomplete if any PR or page failed."""
    owner, name = api.client.repo.split("/")
    rows = {}
    complete = False
    dropped = 0
    after = None
    step = size
    for _ in range(pages):
        try:
            page = _page(api, owner, name, step, after)
            info = page["pageInfo"]
            more = info["hasNextPage"] is not False
            cursor = info["endCursor"]
        except (ForgeError, *_BAD):
            if step == 1:
                break
            step = 1  # one PR per request isolates a PR too large for the API
            continue
        step = size
        for node in page["nodes"]:
            try:
                row = _row(api, node)
            except (ForgeError, *_BAD):
                dropped += 1  # the row is absent, so the collection is incomplete
                continue
            rows[row["pr"]] = row
        if not more:
            complete = True
            break
        if not cursor or cursor == after:
            break
        after = cursor
    return Collection(tuple(rows.values()), complete and not dropped)

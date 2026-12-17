"""Bound the landing read and confirm long PRs before using any of their evidence."""

from hashlib import sha256
from time import monotonic

from aos.core.api import Refused, encode

PAGE = 100
MAX_PAGES = 10
MAX_BYTES = 16 * 1024 * 1024
MAX_SECONDS = 30

# This is also the allowlist of variable and field names in each generated query.
FIELDS = {
    "closingIssuesReferences": "id number state repository {nameWithOwner}",
    "comments": "id url body createdAt updatedAt author {login}",
    "reviews": "id url body submittedAt updatedAt author {login}",
    "reviewThreads": "id isResolved",
    "commits": "commit {oid message}",
    "contexts": "__typename ... on CheckRun {id status conclusion} ... on StatusContext {id state}",
}
HEADER = """
    id updatedAt number state isDraft headRefOid headRefName headRepository {id} baseRefOid baseRefName
    mergeable mergeStateStatus reviewDecision body autoMergeRequest {enabledAt}
"""


def query(active):
    """Advance each unfinished connection with its own opaque variable."""
    args = ["$org:String!", "$repo:String!", "$pr:Int!"]
    parts = {}
    for name in active:
        args.append(f"${name}:String")
        parts[name] = (
            f"{name}(first:{PAGE},after:${name}) {{ totalCount "
            f"pageInfo {{ hasNextPage endCursor }} nodes {{ {FIELDS[name]} }} }}"
        )
    contexts = parts.pop("contexts", "")
    return f"""
    query Landing({",".join(args)}) {{
      repository(owner:$org, name:$repo) {{
        id nameWithOwner defaultBranchRef {{name}}
        pullRequest(number:$pr) {{
          {HEADER}
          {" ".join(parts.values())}
          last:commits(last:1) {{ nodes {{ commit {{
            oid statusCheckRollup {{state {contexts}}}
          }} }} }}
        }}
      }}
    }}
    """


def _extend(name, connection, target, seen, cursors):
    count, nodes, info = (
        connection["totalCount"],
        connection["nodes"],
        connection["pageInfo"],
    )
    if type(count) is not int or count < 0 or not isinstance(nodes, list):
        raise Refused("landing.incomplete_github_page")
    if count > MAX_PAGES * PAGE:
        raise Refused("landing.page_budget")
    if count != target["totalCount"] or len(nodes) != min(
        PAGE, count - len(target["nodes"])
    ):
        raise Refused("landing.incomplete_github_page")
    for node in nodes:
        key = node["commit"]["oid"] if name == "commits" else node["id"]
        if not isinstance(key, str) or not key or key in seen:
            raise Refused("landing.duplicate_or_invalid_node")
        seen.add(key)
    target["nodes"].extend(nodes)
    more = len(target["nodes"]) < count
    if info["hasNextPage"] is not more:
        raise Refused("landing.incomplete_github_page")
    cursor = info["endCursor"]
    if more or cursor is not None:
        if (
            not isinstance(cursor, str)
            or not cursor
            or len(cursor) > 4096
            or cursor in cursors
        ):
            raise Refused("landing.invalid_cursor")
        cursors.add(cursor)
    return cursor if more else None


def _split(row, active):
    """Separate moving pages from the PR and CI metadata required on every read."""
    header = dict(row)
    pages = {key: header.pop(key) for key in active if key != "contexts"}
    last = row["last"]["nodes"]
    if len(last) != 1 or last[0]["commit"]["oid"] != row["headRefOid"]:
        raise Refused("landing.unknown_ci_head")
    rollup = last[0]["commit"]["statusCheckRollup"]
    if rollup is not None:
        rollup = dict(rollup)
        if "contexts" in active:
            pages["contexts"] = rollup.pop("contexts")
    header["last"] = {
        "nodes": [{"commit": {"oid": row["headRefOid"], "statusCheckRollup": rollup}}]
    }
    return header, pages


def read(forge, pr, head, *, repository_id=None):
    """Return one complete view. Replay long reads in reverse, first page last."""
    org, repo = forge.repo.split("/")
    deadline = monotonic() + MAX_SECONDS
    remaining = MAX_BYTES

    def fetch(payload):
        nonlocal remaining
        if monotonic() >= deadline:
            raise Refused("landing.read_timeout")
        result = forge.api("graphql", payload)
        if result.get("errors"):
            raise Refused("landing.partial_github_read")
        remote = result["data"]["repository"]
        raw = encode(remote)
        remaining -= len(raw)
        if remaining < 0:
            raise Refused("landing.response_too_large")
        fingerprint = sha256(raw).digest()
        if monotonic() >= deadline:
            raise Refused("landing.read_timeout")
        return remote, fingerprint

    cursors = {name: None for name in FIELDS}
    used = {name: set() for name in FIELDS}
    seen = {name: set() for name in FIELDS}
    records = {}
    verify = []
    header = branch = None
    while cursors:
        payload = {
            "query": query(cursors),
            "variables": {"org": org, "repo": repo, "pr": pr, **cursors},
        }
        remote, fingerprint = fetch(payload)
        verify.append((payload, fingerprint))
        row = remote["pullRequest"]
        if repository_id is not None and remote["id"] != repository_id:
            raise Refused("landing.destination_mismatch")
        if (
            remote["nameWithOwner"].lower() != forge.repo
            or type(row["number"]) is not int
            or row["number"] != pr
            or row["headRefOid"] != head
            or not isinstance(row["id"], str)
            or not row["id"]
            or not isinstance(row["updatedAt"], str)
            or not row["updatedAt"]
        ):
            raise Refused("landing.stale_head")
        current, pages = _split(row, cursors)
        default = remote["defaultBranchRef"]["name"]
        if header is None:
            header, branch = current, default
        elif current != header or default != branch:
            raise Refused("landing.changed_during_read")
        cursors = {}
        for name, page in pages.items():
            target = records.setdefault(
                name, {"totalCount": page["totalCount"], "nodes": []}
            )
            cursor = _extend(name, page, target, seen[name], used[name])
            if cursor is not None:
                cursors[name] = cursor
    if len(verify) > 1:
        # Confirm bodies, resolutions, closing links and checks as well as counts.
        # Metadata alone misses an edit or replacement at the same head.
        remaining = MAX_BYTES
        for payload, expected in reversed(verify):
            if fetch(payload)[1] != expected:
                raise Refused("landing.changed_during_read")
    if "contexts" in records:
        header["last"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"] = (
            records.pop("contexts")
        )
    return branch, {**header, **records}

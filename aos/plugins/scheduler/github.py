"""Read complete GitHub PR metadata outside the writer. Keep no title or body."""

import json
import re
import subprocess
from functools import partial
from time import time_ns

import msgspec

from aos.core.api import Refused
from aos.core.registry import digest

from . import signals
from .contracts import Observe

REFS = re.compile(
    r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?)\b[:\s]+"
    r"((?:#\d+(?:\s*(?:,|and)\s*)?)+)"
)
FIELDS = (
    signals.FIELDS
    + """
number state headRefOid headRefName body
closingIssuesReferences(first:65) {
    totalCount nodes { number repository { nameWithOwner } }
}
"""
)
PAGES = f"""
query($owner:String!, $name:String!, $cursor:String) {{
 repository(owner:$owner,name:$name) {{
   nameWithOwner
   pullRequests(states:[OPEN],first:50,after:$cursor,orderBy:{{field:CREATED_AT,direction:ASC}}){{
    totalCount pageInfo {{ hasNextPage endCursor }}
    nodes {{ {FIELDS} }}
   }}
 }}
}}
"""
SINGLE = f"""
query($owner:String!, $name:String!, $number:Int!) {{
 repository(owner:$owner,name:$name) {{
   nameWithOwner
   pullRequest(number:$number) {{ {FIELDS} }}
 }}
}}
"""


def query(forge, query, *, failed=None, **params):
    owner, name = forge.repo.split("/")
    try:
        result = forge.api(
            "graphql",
            {"query": query, "variables": {"owner": owner, "name": name, **params}},
        )
    except OSError as exc:
        # gh exits 1 on GraphQL field errors even with sibling data.
        err = exc.__cause__
        if (
            failed is None
            or not isinstance(err, subprocess.CalledProcessError)
            or not err.stdout
        ):
            raise
        result = json.loads(err.stdout)
        if not result.get("errors"):
            raise
    for error in result.get("errors") or ():
        path = error.get("path") or []
        if (
            failed is None
            or len(path) < 4
            or path[:3] != ["repository", "pullRequests", "nodes"]
            or type(path[3]) is not int
            or not 0
            <= path[3]
            < len(result["data"]["repository"]["pullRequests"]["nodes"])
        ):
            raise OSError("partial PR response")
        # A failed signal field does not invalidate the separately verified
        # metadata. Any other path makes the link inventory incomplete.
        signal = len(path) > 4 and path[4] in (
            "commits",
            "reviews",
            "reviewDecision",
            "comments",
            "labels",
            "mergeable",
            "reviewThreads",
        )
        failed[path[3]] = signal and failed.get(path[3], True)
    repo = result["data"]["repository"]
    if repo["nameWithOwner"].lower() != forge.repo:
        raise Refused("scheduler.wrong_repository")
    return repo


def metadata(forge, node, generation):
    links = node["closingIssuesReferences"]
    if (
        not isinstance(links["nodes"], list)
        or type(links["totalCount"]) is not int
        or len(links["nodes"]) != links["totalCount"]
    ):
        raise OSError("incomplete closing issues")
    issues = {
        int(n)
        for group in REFS.findall(node["body"])
        for n in re.findall(r"#([0-9]+)", group)
    }
    for issue in links["nodes"]:
        if issue["repository"]["nameWithOwner"].lower() == forge.repo:
            if type(issue["number"]) is not int:
                raise OSError("invalid issue number")
            issues.add(issue["number"])
    return msgspec.convert(
        {
            "pr": node["number"],
            "state": node["state"].lower(),
            "branch": node["headRefName"],
            "head": node["headRefOid"],
            "issues": sorted(issues),
            "generation": generation,
        },
        Observe,
    )


def extract(forge, node, generation, *, fetch=None, progress=None):
    row = metadata(forge, node, generation)
    status = signals.extract(node, fetch or partial(query, forge), progress=progress)
    return msgspec.structs.replace(
        row, signals=msgspec.convert(msgspec.to_builtins(status), type(status))
    )


def read(forge, verify, generation):
    rows = {}
    cursor = total = None
    seen = set()
    for _ in range(100):
        page = query(forge, PAGES, cursor=cursor)["pullRequests"]
        if total is None:
            total = page["totalCount"]
        if (
            type(total) is not int
            or page["totalCount"] != total
            or not isinstance(page["nodes"], list)
        ):
            raise OSError("open PR count changed")
        for node in page["nodes"]:
            row = extract(forge, node, generation)
            if row.pr in rows or row.state != "open":
                raise OSError("open PRs changed during the read")
            rows[row.pr] = row
        info = page["pageInfo"]
        if info["hasNextPage"] is False:
            if len(rows) != total:
                raise OSError("incomplete open PR list")
            break
        cursor = info["endCursor"]
        if (
            info["hasNextPage"] is not True
            or not isinstance(cursor, str)
            or not cursor
            or cursor in seen
        ):
            raise OSError("invalid open PR cursor")
        seen.add(cursor)
    else:
        raise OSError("open PR page budget exceeded")
    for number in sorted(set(verify) - rows.keys()):
        row = extract(
            forge, query(forge, SINGLE, number=number)["pullRequest"], generation
        )
        if row.pr != number or row.state not in ("merged", "closed"):
            raise OSError("missing open PR lacks terminal evidence")
        rows[number] = row
    return list(rows.values())


def synchronize(authority, forge, verify=(), *, targeted=False):
    started_ms = time_ns() // 1_000_000
    prior = authority.provider_call("scheduler.snapshot", {})
    if prior.exit_code:
        return prior
    generation = prior.data["generation"] + 1
    if targeted or getattr(authority, "service_generation", None):
        from .poll import poll

        return poll(authority, forge, prior.data, started_ms, targets=verify)
    try:
        rows = read(forge, set(verify) | set(prior.data["prs"]), generation)
    except (AttributeError, TypeError, KeyError, ValueError, OverflowError) as exc:
        raise OSError("invalid PR evidence. Recheck GitHub and retry.") from exc
    return authority.provider_call(
        "scheduler.sync",
        {
            "source": digest(forge.repo),
            "generation": generation,
            "rows": rows,
            "started_ms": started_ms,
        },
    )

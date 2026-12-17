"""Read bounded forge evidence without changing the scheduler's snapshot."""

from itertools import combinations

import msgspec

from aos.core.api import Refused
from aos.core.types import Head
from aos.plugins.landing import preflight
from aos.plugins.scheduler.github import query

CLOSING = """
query($owner:String!, $name:String!, $number:Int!) {
  repository(owner:$owner,name:$name) {
    nameWithOwner
    pullRequest(number:$number) {
      number state headRefOid body
      closingIssuesReferences(first:100) {totalCount nodes {number state repository {nameWithOwner}}}
      commits(first:100) {totalCount nodes {commit {oid message}}}
    }
  }
}
"""
OPEN = """
query($owner:String!,$name:String!){
  repository(owner:$owner,name:$name) {
    nameWithOwner
    pullRequests(first:100,states:[OPEN]) { totalCount nodes { number isDraft headRefOid } }
  }
}
"""


def closing(forge, pr, expected):
    row = query(forge, CLOSING, number=pr)["pullRequest"]
    if not row or row["number"] != pr or row["state"] != "OPEN":
        raise Refused("project.open_pr_required")
    head = msgspec.convert(row["headRefOid"], Head)
    links = preflight._nodes(row["closingIssuesReferences"])
    linked = {r["number"] for r in links}
    commits = preflight._nodes(row["commits"])
    if len({c["commit"]["oid"] for c in commits}) != len(commits) or len(links) != len(
        linked
    ):
        raise ValueError("duplicate closing evidence")
    body = preflight._closed(row["body"], forge.repo)
    extra = set()
    for commit in commits:
        extra.update(preflight._closed(commit["commit"]["message"], forge.repo))
    wanted = set(expected) if expected is not None else linked
    result = {
        "pr": pr,
        "head": head,
        "forge": sorted(linked),
        "body": sorted(body),
        "commits": sorted(extra),
        "expected": sorted(wanted),
    }
    try:
        preflight.closing(row, forge.repo, wanted)
    except Refused as exc:
        if str(exc) != "landing.closing_intent_mismatch":
            raise
        return {**result, "ok": False}
    return {**result, "ok": True}


def fetch(forge, pr):
    row = forge.api(f"repos/{forge.repo}/pulls/{pr}")
    if (
        row["number"] != pr
        or row["state"] != "open"
        or any(
            row[k]["repo"]["full_name"].lower() != forge.repo for k in ("head", "base")
        )
    ):
        raise Refused("project.open_local_pr_required")
    return {
        "pr": pr,
        "base": row["base"]["ref"],
        "base_sha": msgspec.convert(row["base"]["sha"], Head),
        "branch": row["head"]["ref"],
        "head": msgspec.convert(row["head"]["sha"], Head),
        "count": row["changed_files"],
        "draft": row["draft"],
    }


def verify(forge, entries):
    for row in entries:
        if fetch(forge, row["pr"]) != row:
            raise Refused("project.moved")


def take(prs):
    if len(prs) > 24 or len(prs) != len(set(prs)):
        raise Refused("project.expected_up_to_24_unique_prs")


def compare(forge, base, head):
    data = forge.api(f"repos/{forge.repo}/compare/{base}...{head}?per_page=1")
    if data["base_commit"]["sha"] != base:
        raise Refused("project.wrong_base")
    return msgspec.convert(data["merge_base_commit"]["sha"], Head)


def stack(forge, prs):
    take(prs)
    if len(prs) < 2:
        raise Refused("project.two_prs_required")
    rows = [fetch(forge, n) for n in prs]
    result = []
    next_pr = None
    for i, row in enumerate(rows):
        has_lower = None
        if i:
            lower = rows[i - 1]
            if row["base"] != lower["branch"] or row["base_sha"] != lower["head"]:
                raise Refused("project.base_mismatch")
            has_lower = compare(forge, lower["head"], row["head"]) == lower["head"]
            if not has_lower and next_pr is None:
                next_pr = row["pr"]
        result.append(
            {"pr": row["pr"], "base": row["base"], "contains_lower": has_lower}
        )
    verify(forge, rows)
    return {"stack": result, "next": next_pr}


def files(forge, row):
    count = row["count"]
    if type(count) is not int or not 0 < count <= 3000:
        raise Refused("project.files_limit")
    names, previous = set(), set()
    for start in range(0, count, 100):
        page = forge.api(
            f"repos/{forge.repo}/pulls/{row['pr']}/files?per_page=100&page={start // 100 + 1}"
        )
        if not isinstance(page, list) or len(page) != min(100, count - start):
            raise ValueError("incomplete file list")
        for entry in page:
            if not isinstance(entry["filename"], str) or not entry["filename"]:
                raise ValueError("invalid path")
            names.add(entry["filename"])
            if entry.get("previous_filename"):
                previous.add(entry["previous_filename"])
    if len(names) != count:
        raise ValueError("duplicate file path")
    return names | previous


def selected(forge):
    page = query(forge, OPEN)["pullRequests"]
    rows = preflight._nodes(page)
    if len({row["number"] for row in rows}) != len(rows) or any(
        type(r["isDraft"]) is not bool for r in rows
    ):
        raise ValueError("invalid open pull list")
    return {r["number"]: r["headRefOid"] for r in rows if not r["isDraft"]}


def collisions(forge, prs):
    opened = None
    if not prs:
        opened = selected(forge)
        prs = sorted(opened)
    take(prs)
    rows = [fetch(forge, n) for n in prs]
    if opened is not None and any(
        r["draft"] or r["head"] != opened[r["pr"]] for r in rows
    ):
        raise Refused("project.moved")
    if sum(r["count"] for r in rows) > 3000:
        raise Refused("project.files_limit")
    paths = {row["pr"]: files(forge, row) for row in rows}
    verify(forge, rows)
    if opened is not None and opened != selected(forge):
        raise Refused("project.moved")
    matches = []
    colliding = set()
    for a, b in combinations(sorted(paths), 2):
        overlap = paths[a] & paths[b]
        if overlap:
            colliding.update((a, b))
            matches.append(
                {"prs": [a, b], "count": len(overlap), "sample": sorted(overlap)[:3]}
            )
    sizes = {r["pr"]: r["count"] for r in rows}
    return {
        "collisions": matches,
        "files": sizes,
        "order": sorted(prs, key=lambda n: (n not in colliding, -sizes[n], n)),
    }

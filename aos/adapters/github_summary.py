"""A hint for skipping one GitHub poll. Only REST imports observations."""

import json

from .github import digest, exact

COMMON = """
  updatedAt state title
  labels(first:20) { totalCount nodes { name } }
  comments(last:1) { totalCount nodes { id updatedAt } }
"""
PR = """
  headRefOid baseRefOid baseRefName isDraft mergeable
  reviews(last:1) { totalCount nodes { id state } }
  commits(last:1) { nodes { commit { statusCheckRollup { state } } } }
"""


def connection(row, name, limit):
    data = row[name]
    count, nodes = data["totalCount"], data["nodes"]
    if type(count) != int or count < 0 or not isinstance(nodes, list) or len(nodes) != min(limit, count):
        raise ValueError
    return nodes


def signature(row, pr):
    if not exact(row["updatedAt"]) or row["state"] not in ("OPEN", "CLOSED", "MERGED"):
        return
    if not isinstance(row["title"], str):
        return
    for label in connection(row, "labels", 20):
        if not isinstance(label["name"], str):
            return
    for comment in connection(row, "comments", 1):
        if not isinstance(comment["id"], str) or not comment["id"] or not exact(comment["updatedAt"]):
            return
    if pr:
        if (not all(isinstance(row[k], str) and row[k] for k in ("headRefOid", "baseRefOid", "baseRefName"))
                or type(row["isDraft"]) != bool
                or row["mergeable"] not in ("MERGEABLE", "CONFLICTING", "UNKNOWN")):
            return
        for review in connection(row, "reviews", 1):
            if (not isinstance(review["id"], str) or not review["id"]
                    or review["state"] not in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING")):
                return
        commit, = row["commits"]["nodes"]
        rollup = commit["commit"]["statusCheckRollup"]
        if not rollup or rollup["state"] not in ("SUCCESS", "FAILURE", "ERROR"):
            return
    return [digest(json.dumps(row, sort_keys=True).encode()), row["comments"]["totalCount"]]


def summaries(client, sources):
    first = sources[0]
    owner, name = first.repo.split("/")
    fields = {}
    for i, source in enumerate(sources):
        pr = source.topic.startswith("pr:")
        kind = "pullRequest" if pr else "issue"
        fields[f"t{i}"] = f"{kind}(number:{source.number}) {{ {COMMON} {PR if pr else ''} }}"
    query = """query($owner:String!, $name:String!) {
      repository(owner:$owner, name:$name) { databaseId
    """ + "\n".join(f"{alias}: {field}" for alias, field in fields.items()) + " } }"
    result = client("graphql", "POST", dict(query=query, variables=dict(owner=owner, name=name)), timeout=8)
    repo = result["data"]["repository"]
    if repo["databaseId"] != first.repo_id:
        return {}
    failed = set()
    for error in result.get("errors", []):
        path = error["path"]
        if path[0] != "repository" or path[1] not in fields:
            return {}
        failed.add(path[1])
    values = {}
    for alias, source in zip(fields, sources):
        if alias not in failed:
            try:
                values[source.key] = signature(repo[alias], source.topic.startswith("pr:"))
            except (KeyError, TypeError, ValueError):
                pass
    return values

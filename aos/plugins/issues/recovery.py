"""Absence requires a fenced publisher and complete, empty destination evidence."""

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Head, Number
from aos.plugins import effects
from aos.plugins.scheduler.contracts import Branch
from aos.plugins.scheduler.github import query

ABSENCE = """
query($owner:String!, $name:String!, $branch:String!, $head:GitObjectID!) {
 repository(owner:$owner,name:$name) {
   nameWithOwner
   pullRequests(first:1,headRefName:$branch,states:[OPEN,CLOSED,MERGED]) {
     totalCount nodes { number }
   }
   object(oid:$head) { ... on Commit { oid associatedPullRequests(first:1) {
     totalCount nodes { number }
   } } }
 }
}
"""


class Pending(Wire):
    issue: Number
    marker: Name
    execution: Name


class Candidate(Wire):
    branch: Branch
    head: Head
    attempt: Number


class Resolution(Pending):
    attempt: Number
    head: Head
    branch: Branch


def check(ctx, p):
    row = ctx.get("issue/draft/" + p.marker)
    if (
        not row
        or row["issue"] != p.issue
        or row["phase"] != "pending"
        or ctx.get(f"issue/pending/{p.issue}") != p.marker
    ):
        raise Refused("issue.pending_required")
    effect = ctx.get("effect/" + row["effect"]["key"]) or {}
    if (
        effect.get("execution") != p.execution
        or effect.get("seat") != row["owner"]
        or effect.get("kind") != "draft"
        or effect.get("issue") != p.issue
        or effect.get("attempt") != row["effect"]["attempt"]
        or effect.get("phase") != "pending"
    ):
        raise Refused("issue.attempt_changed")
    receiver = ctx.get("execution/" + p.execution) or {}
    fence = ctx.get("route/" + digest(receiver.get("route"))) or {}
    if (
        receiver.get("active") is not False
        or receiver.get("seat") != row["owner"]
        or not receiver.get("evidence")
        or receiver["evidence"] != fence.get("evidence")
        or fence.get("active") is not False
        or fence.get("execution") != p.execution
        or fence.get("seat") != row["owner"]
    ):
        raise Refused("issue.shutdown_required")
    return {"branch": row["branch"], "head": row["head"], "attempt": effect["attempt"]}


def resolve(ctx, p):
    if check(ctx, p) != {"branch": p.branch, "head": p.head, "attempt": p.attempt}:
        raise Refused("issue.attempt_changed")
    path = "issue/draft/" + p.marker
    receipt = effects.reconcile(
        ctx,
        effects.Resolve(
            key=ctx.get(path)["effect"]["key"],
            attempt=p.attempt,
            outcome="absent",
            evidence=digest(
                [p.marker, p.branch, p.head, p.execution, p.attempt, "verified-empty"]
            ),
        ),
    )
    ctx.delete(path)
    ctx.delete(f"issue/pending/{p.issue}")
    return receipt


def recover(authority, forge, **params):
    if not authority.store.production or authority.store.repository != forge.repo:
        raise Refused("issue.managed_required")
    candidate = authority.provider_call("issue.candidate", params)
    if candidate.exit_code:
        return candidate
    branch, head = candidate.data["branch"], candidate.data["head"]
    try:
        observed = query(forge, ABSENCE, branch=branch, head=head)
        commit = observed["object"]
        empty = {"totalCount": 0, "nodes": []}
        if commit["oid"] != head or any(
            rows != empty or type(rows["totalCount"]) is not int
            for rows in (observed["pullRequests"], commit["associatedPullRequests"])
        ):
            raise Refused("issue.absence_unverified")
    except (KeyError, TypeError, AttributeError) as exc:
        raise Refused("issue.absence_unverified") from exc
    return authority.provider_call("issue.recover", {**params, **candidate.data})


operations = (
    Operation(
        "issue.candidate",
        Pending,
        check,
        ("operator",),
        "issue.draft.inspected",
        Candidate,
        kind="read",
        internal=True,
    ),
    Operation(
        "issue.recover",
        Resolution,
        resolve,
        ("operator",),
        "issue.draft.absent",
        effects.Receipt,
        internal=True,
        replay="resource",
    ),
)

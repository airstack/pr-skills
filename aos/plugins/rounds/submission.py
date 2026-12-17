"""Gather complete review evidence before requesting a change from the authority."""

import click

from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from .github import observe


def current(workspace, authority, pr, head, repo, issues, owner=None):
    repo = repo or workspace.repository
    if not repo:
        raise click.UsageError(
            "Supply --repo OWNER/REPOSITORY outside an enrolled checkout."
        )
    workspace.verify_repository(repo)
    if not issues:
        assignment = authority.call(
            "scheduler.status", {"owner": owner or workspace.caller.seat}
        )
        if (
            not assignment.exit_code
            and assignment.data["phase"] == "dispatched"
            and pr in assignment.data["prs"]
        ):
            issues = assignment.data["issues"]
    return observe(GitHub(repo), pr, issues, head)


def submit(workspace, operation, pr, head, repo, issues, **payload):
    with workspace.authority(
        readonly=operation in {"review.status", "review.verify"}
    ) as authority:
        evidence = current(
            workspace, authority, pr, head, repo, issues, payload.get("owner")
        )
        if operation != "review.classify":
            payload["head"] = head
        deliver(
            authority.provider_call(
                operation, {"pr": pr, "evidence": evidence, **payload}
            )
        )

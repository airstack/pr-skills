"""Gather complete review evidence before requesting a change from the authority."""

from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from .github import observe


def submit(workspace, operation, pr, head, repo, issues, **payload):
    workspace.verify_repository(repo)
    with workspace.authority(
        readonly=operation in {"review.status", "review.verify"}
    ) as authority:
        evidence = observe(GitHub(repo), pr, issues, head)
        if operation != "review.classify":
            payload["head"] = head
        deliver(
            authority.provider_call(
                operation, {"pr": pr, "evidence": evidence, **payload}
            )
        )

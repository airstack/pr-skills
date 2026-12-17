import click

from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..github import dispatch

NUMBER = click.IntRange(1, 2**63 - 1)


def target(fn):
    fn = click.option("--repo", required=True, help="GitHub OWNER/REPOSITORY.")(fn)
    fn = click.option("--request", required=True, help="Stable scheduler request ID.")(
        fn
    )
    return click.argument("issue", type=NUMBER)(fn)


def invoke(workspace, repo, op, payload):
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        deliver(dispatch(authority, GitHub(repo), op, payload))

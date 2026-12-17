import click

from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..github import synchronize


@click.command()
@click.option("--repo", required=True, help="GitHub OWNER/REPOSITORY.")
@click.option(
    "--pr",
    multiple=True,
    type=click.IntRange(1, 2**63 - 1),
    help="Also verify a named PR if absent from the open list. Repeatable.",
)
@click.pass_obj
def sync(workspace, repo, pr):
    """Read GitHub links and commit verified scheduler evidence.

    With --pr, prioritize named PRs and isolate unrelated gaps. Without
    --pr, require a complete snapshot. This never posts to GitHub.

    Example
      aos scheduler sync --repo example/project --pr 42
    """
    with workspace.authority() as authority:
        forge = GitHub(repo)
        if workspace.repository and workspace.repository.lower() != forge.repo:
            raise click.UsageError("repository does not match workspace")
        workspace.verify_repository(repo)
        deliver(synchronize(authority, forge, pr, targeted=bool(pr)))

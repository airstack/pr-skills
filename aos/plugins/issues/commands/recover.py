import click

from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..recovery import recover as resolve
from ._common import NUMBER


@click.command()
@click.argument("issue", type=NUMBER)
@click.option("--repo", required=True)
@click.option("--marker", required=True, help="Pending marker from issue inspect.")
@click.option(
    "--execution",
    required=True,
    help="Original publisher execution, fenced by handoff.",
)
@click.option("--settled", is_flag=True, help="Confirm no request is still in flight.")
@click.pass_obj
def recover(workspace, repo, settled, **params):
    """Confirm an absent draft after shutdown. This never opens a PR.

    Example
      aos issue recover 42 --repo org/repo --marker MARKER --execution OLD --settled
    """
    if not workspace.managed or workspace.receiver or not settled:
        raise click.UsageError("requires the enrolled operator and --settled")
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        deliver(resolve(authority, GitHub(repo), **params))

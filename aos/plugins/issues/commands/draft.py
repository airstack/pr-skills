import click

from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..github import publish as create
from ._common import target


@click.command()
@target
@click.option(
    "--branch", required=True, help="Already pushed branch in the same repository."
)
@click.option("--head", required=True, help="Expected 40-character branch tip SHA.")
@click.option("--base", required=True, help="Target branch.")
@click.option("--title", required=True)
@click.option("--body-file", required=True, type=click.File("r", encoding="utf-8"))
@click.option("--refs", is_flag=True, help="Use Refs instead of Closes.")
@click.option("--publish", is_flag=True, help="Authorize opening the draft on GitHub.")
@click.pass_obj
def draft(workspace, repo, body_file, publish, **params):
    """Open a draft for the assigned issue. Repeat unchanged to reconcile.

    Example
      aos issue draft 42 --repo org/repo --request work42 --branch task --head SHA --base main --title Fix --body-file body.md --publish
    """
    if not workspace.managed or not workspace.receiver or not publish:
        raise click.UsageError("requires --repo-root, a bound owner and --publish")
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        deliver(
            create(
                authority,
                GitHub(repo),
                body=body_file.read(32001),
                publish=publish,
                **params,
            )
        )

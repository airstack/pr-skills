import click

from aos.core.context import emit
from aos.plugins.board.github import GitHub

from ..brief import brief as write_brief
from ._common import NUMBER


@click.command()
@click.argument("kind", type=click.Choice(["issue", "pr"]))
@click.argument("number", type=NUMBER)
@click.option("--repo", required=True)
@click.pass_obj
def brief(workspace, kind, number, repo):
    """Write an issue with comments or a PR with changed files to private Markdown.

    Example
      aos issue brief pr 7 --repo org/repo
    """
    workspace.verify_repository(repo)
    with workspace.authority():
        emit(write_brief(workspace.root, GitHub(repo), kind, number))

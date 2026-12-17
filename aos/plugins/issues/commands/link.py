import click

from ._common import NUMBER, invoke, target


@click.command()
@target
@click.option(
    "--pr", required=True, type=NUMBER, help="PR that already links this issue."
)
@click.option("--branch", required=True)
@click.option("--head", required=True, help="Expected 40-character PR head SHA.")
@click.pass_obj
def link(workspace, repo, **params):
    """Bind the current PR to your assignment without changing GitHub.

    Example
      aos issue link 42 --pr 7 --repo org/repo --branch task --head SHA --request work42
    """
    invoke(workspace, repo, "issue.link", params)

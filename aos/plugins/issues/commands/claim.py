import click

from ._common import NUMBER, invoke, target


@click.command()
@target
@click.option("--owner", required=True, help="Bound owner seat under this supervisor.")
@click.option(
    "--pr", type=NUMBER, help="Include this linked, open PR and its verified issues."
)
@click.option(
    "--terminal", required=True, type=click.Choice(["review", "build", "land"])
)
@click.pass_obj
def claim(workspace, repo, **params):
    """Reserve an open issue and dispatch its owner in one transaction.

    Example
      aos issue claim 42 --repo org/repo --owner owner7 --request work42 --terminal build
    """
    invoke(workspace, repo, "issue.claim", params)

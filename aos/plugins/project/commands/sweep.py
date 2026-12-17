import click

from ._common import NUMBER, read


@click.command()
@click.option("--lane", help="Only PRs assigned to this lane.")
@click.option(
    "--after",
    type=click.IntRange(0, 2**63 - 1),
    default=0,
    help="Start after this PR number.",
)
@click.option("--limit", type=click.IntRange(1, 40), default=20, show_default=True)
@click.option(
    "--generation", type=NUMBER, help="Require this scheduler snapshot generation."
)
@click.pass_obj
def sweep(ws, **params):
    """Read one page of the open PR snapshot without polling GitHub.

    Example
      aos pr sweep --lane deploy
    """
    read(ws, "sweep", **params)

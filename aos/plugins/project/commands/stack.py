import click

from .. import github
from ._common import NUMBER, observed


@click.command()
@click.argument("prs", type=NUMBER, nargs=-1, required=True)
@observed
def stack(ws, forge, prs):
    """Check a linear PR stack bottom first and name the first missing ancestor.

    Example
      aos pr stack 7 8 --repo org/repo
    """
    return github.stack(forge, prs)

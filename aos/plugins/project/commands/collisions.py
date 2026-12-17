import click

from .. import github
from ._common import NUMBER, observed


@click.command()
@click.argument("prs", type=NUMBER, nargs=-1)
@observed
def collisions(ws, forge, prs):
    """Find file overlaps. Omit numbers for all open PRs out of draft.

    Example
      aos pr collisions 7 8 --repo org/repo
    """
    return github.collisions(forge, prs)

import click

from ..github import closing
from ._common import NUMBER, observed


@click.command()
@click.argument("pr", type=NUMBER)
@click.option(
    "--expect",
    multiple=True,
    type=NUMBER,
    help="Exact issue to close. Repeat for several.",
)
@click.option("--none", is_flag=True, help="Require no closing links.")
@observed
def closing_intent(ws, forge, pr, expect, none):
    """Check GitHub closing links against the PR body and every commit message.

    Example
      aos pr closing-intent 7 --repo org/repo --expect 42
    """
    if none and expect:
        raise click.UsageError("choose --none or --expect")
    return closing(forge, pr, () if none else expect or None)

import click

from ._common import read


@click.command("status")
@click.pass_obj
def summary(ws):
    """Count live seats, assignments, open PRs and pending obligations.

    Example
      aos project status
    """
    read(ws, "status")

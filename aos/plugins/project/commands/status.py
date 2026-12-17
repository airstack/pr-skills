import click

from ._common import NUMBER, read


@click.command()
@click.argument("pr", type=NUMBER)
@click.pass_obj
def status(ws, pr):
    """Show the recorded PR head, review, holds and queue status.

    Example
      aos pr status 7
    """
    read(ws, "pr", pr=pr)

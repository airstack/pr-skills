import click

from ._edit import options, run


@click.command()
@options(heartbeat=True)
@click.pass_obj
def heartbeat(workspace, **kwargs):
    """Refresh the running director's presence on the current board.

    Example
      aos board heartbeat 42 --intent tick-17 --publish
    """
    run(workspace, "heartbeat", **kwargs)

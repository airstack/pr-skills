import click

from aos.core.context import deliver


@click.command()
@click.option("--after", type=click.IntRange(min=0), default=0)
@click.pass_obj
def inbox(workspace, after):
    """List outstanding lane orders, oldest first, without consuming them.

    Example
      aos --as c c1 board inbox
    """
    with workspace.authority() as authority:
        deliver(authority.call("board.inbox", {"after": after}))

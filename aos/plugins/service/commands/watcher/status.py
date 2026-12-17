import click

from aos.core.context import emit
from aos.core.watcher import client


@click.command()
@click.pass_obj
def status(workspace):
    """Show generation and waiter count without starting the watcher.

    \b
    Example
      aos service watcher status
    """
    emit(client.status(workspace.root))

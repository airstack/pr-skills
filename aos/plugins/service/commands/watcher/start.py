import click

from aos.core.context import emit
from aos.core.watcher.client import ensure


@click.command()
@click.pass_obj
def start(workspace):
    """Ensure one watcher is ready. Offline demos exit after 60 idle seconds.

    \b
    Example
      aos service watcher start
    """
    emit(ensure(workspace.root))

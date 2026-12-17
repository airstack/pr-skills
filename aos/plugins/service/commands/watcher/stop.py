import click

from aos.core.context import emit
from aos.core.watcher.client import request


@click.command()
@click.pass_obj
def stop(workspace):
    """End active waits and stop this watcher. The next wait may restart it.

    \b
    Example
      aos service watcher stop
    """
    if workspace.receiver:
        raise click.ClickException("operator required to stop the watcher")
    try:
        emit(request(workspace.root, "stop"))
    except (FileNotFoundError, ConnectionError):
        emit({"state": "off"})

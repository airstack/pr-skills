import click

from .repair import repair
from .start import start
from .status import status
from .stop import stop


@click.group()
def watcher():
    """Diagnose the shared local notification watcher.

    \b
    Example
      aos service watcher status
    """


for command in (start, status, stop, repair):
    watcher.add_command(command)

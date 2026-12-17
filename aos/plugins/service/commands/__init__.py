import click

from .watcher import watcher


@click.group()
def service():
    """Inspect and control shared fleet services.

    \b
    Example
      aos service watcher status
    """


service.add_command(watcher)

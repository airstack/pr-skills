import click

from .complete import complete
from .current import current
from .files import files


@click.group()
def protocol():
    """Inspect and record required protocol reads.

    Example
      aos protocol current --help
    """


for subcommand in (
    current,
    files,
    complete,
):
    protocol.add_command(subcommand)

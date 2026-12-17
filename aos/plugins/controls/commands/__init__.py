import click

from .hold import hold
from .release import release


@click.group()
def control():
    """Place or release scoped holds on fleet operations.

    Example
      aos control hold --help
    """


for subcommand in (
    hold,
    release,
):
    control.add_command(subcommand)

import click

from .bind import bind
from .continue_ import continue_
from .inventory import inventory
from .retire import retire
from .retire_batch import retire_batch
from .status import status


@click.group()
def seat():
    """Bind, inspect, replace and retire fleet receivers.

    Example
      aos seat bind --help
    """


for subcommand in (
    bind,
    inventory,
    status,
    continue_,
    retire,
    retire_batch,
):
    seat.add_command(subcommand)

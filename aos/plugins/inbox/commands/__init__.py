import click

from .ack import ack
from .cancel import cancel
from .clear import clear
from .list_ import list_
from .read import read
from .send import send
from .status import status


@click.group()
def inbox():
    """Publish and acknowledge scoped instructions.

    Example
      aos inbox send --help
    """


for subcommand in (
    send,
    list_,
    read,
    cancel,
    clear,
    status,
    ack,
):
    inbox.add_command(subcommand)

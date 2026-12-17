import click

from .answer import answer
from .ask import ask
from .close import close
from .escalate import escalate
from .status import status


@click.group()
def decision():
    """Request advice and rulings, then record their resolution.

    Example
      aos decision ask --help
    """


for subcommand in (
    ask,
    answer,
    close,
    escalate,
    status,
):
    decision.add_command(subcommand)

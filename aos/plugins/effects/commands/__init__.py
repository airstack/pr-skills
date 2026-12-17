import click

from .prepare import prepare
from .reconcile import reconcile
from .status import status


@click.group()
def effect():
    """Track manual external actions and reconcile uncertain outcomes.

    Example
      aos effect prepare --help
    """


for subcommand in (
    prepare,
    status,
    reconcile,
):
    effect.add_command(subcommand)

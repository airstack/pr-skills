"""Offline previews and explicit steps for stopped fleets."""

import click

from .convert import convert
from .fence import fence
from .inventory import inventory
from .promote import promote
from .rollback import rollback


@click.group()
def migration():
    """Preview a v0.8.5 conversion or move a stopped fleet under operator control.

    \b
    Example
      aos migration inventory /private/copy
    """


migration.add_command(inventory)
migration.add_command(convert)
migration.add_command(fence)
migration.add_command(rollback)
migration.add_command(promote)
commands = (migration,)

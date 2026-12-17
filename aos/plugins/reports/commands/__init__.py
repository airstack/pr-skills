import click

from .check import check
from .digest import digest
from .directory import directory
from .has import has
from .last import last
from .listing import listing
from .new import new
from .required import required


@click.group()
def reports():
    """Write and inspect private Markdown reports on this machine.

    Example
      aos reports list --since 1d
    """


for command in (directory, required, new, check, has, listing, digest, last):
    reports.add_command(command)

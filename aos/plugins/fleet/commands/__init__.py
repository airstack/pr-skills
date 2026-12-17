import click

from .init import init
from .reset import reset
from .upgrade import upgrade


@click.group()
def fleet():
    """Initialize an enrolled repository shared by its linked worktrees.

    Example
      aos --operator fleet init --repo example/project
    """


fleet.add_command(init)
fleet.add_command(upgrade)
fleet.add_command(reset)

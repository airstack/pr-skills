import click

from .init import init
from .upgrade import upgrade


@click.group()
def fleet():
    """Initialize an enrolled repository shared by its linked worktrees.

    Example
      aos --repo-root . --operator fleet init --repo example/project
    """


fleet.add_command(init)
fleet.add_command(upgrade)

import click

from ..store import local
from ._common import kind


@click.command("dir")
@click.argument("category", type=kind, required=False)
@click.pass_obj
def directory(workspace, category):
    """Create and print the report directory or one of its subdirectories.

    Example
      aos reports dir sessions
    """
    click.echo(local(workspace).directory(category, create=True))

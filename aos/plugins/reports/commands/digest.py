import click

from ..markdown import digest as summarize
from ..store import local
from ._common import window


@click.command()
@window
@click.pass_obj
def digest(workspace, since):
    """Group report bullets by target and show recorded numbers. Unknown counts use ?.

    Example
      aos reports digest --since 1d
    """
    for line in summarize(local(workspace).load(since=since)):
        click.echo(line)

"""Optional diagnostic history. Reads never touch delivery state."""

import click

from .activity import activity
from .clear import clear
from .prune import prune
from .read import read
from .trace import trace


@click.group()
def events():
    """Read, trace, prune or clear optional diagnostic history.

    History lives in events.sqlite in the workspace. It is disposable.
    A missing event never proves that an action did not happen.

    \b
    Example
      aos events read --limit 20
    """


for command in (read, trace, prune, clear):
    events.add_command(command)

commands = (activity, events)

import click

from .cleanup import cleanup
from .create import create
from .dirty import dirty
from .inspect import inspect
from .link import link
from .prepare import prepare
from .prune import prune
from .scratch import scratch
from .size import size


@click.group()
def workspace():
    """Keep private artifacts and isolated checkouts on this machine.

    Example
      aos workspace scratch --pr 12
    """


for command in (scratch, create, inspect, cleanup, size, dirty, prepare, link, prune):
    workspace.add_command(command)
commands = (workspace,)

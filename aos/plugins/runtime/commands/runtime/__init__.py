import click

from .hooks import hooks
from .inspect import inspect


@click.group()
def runtime():
    """Inspect the local runtime and print optional hook settings.

    Example
      aos runtime inspect
    """


runtime.add_command(inspect)
runtime.add_command(hooks)

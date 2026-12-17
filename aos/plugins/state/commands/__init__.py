import click

from .apply import apply
from .describe import describe
from .export import export
from .plan import plan


@click.group()
def state():
    """Inspect the local authority and current resources.

    \b
    Example
      aos state describe
    """


state.add_command(describe)
state.add_command(export)

state.add_command(plan)
state.add_command(apply)

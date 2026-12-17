import click

from .approve import approve
from .avoid import avoid
from .explain import explain
from .pick import pick


@click.group()
def models():
    """Resolve model policy against local inventory without probing providers.

    Example
      aos models pick coordinator
    """


for command in (approve, avoid, explain, pick):
    models.add_command(command)

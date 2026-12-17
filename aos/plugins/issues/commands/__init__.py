import click

from .brief import brief
from .claim import claim
from .draft import draft
from .inspect import inspect
from .link import link
from .recover import recover


@click.group()
def issue():
    """Inspect, claim and link assigned issues.

    Example
      aos issue inspect 42
    """


for command in (brief, claim, draft, inspect, link, recover):
    issue.add_command(command)

commands = (issue,)

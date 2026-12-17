import click

from .brief import brief
from .closing_intent import closing_intent
from .collisions import collisions
from .known_red import known_red
from .resolution import resolution
from .review_package import review_package
from .stack import stack
from .status import status
from .summary import summary
from .sweep import sweep


@click.group()
def pr():
    """Read scheduler observations and verify pull request evidence.

    Example
      aos pr status 7
    """


@click.group()
def project():
    """Summarize current fleet state without starting the watcher.

    Example
      aos project status
    """


for command in (
    status,
    brief,
    closing_intent,
    collisions,
    stack,
    review_package,
    resolution,
    known_red,
    sweep,
):
    pr.add_command(command)
project.add_command(summary)
commands = (pr, project)

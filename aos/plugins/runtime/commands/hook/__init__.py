import click

from .observe import observe


@click.group()
def hook():
    """Observe Claude and Codex lifecycle changes.

    Example
      aos hook observe claude SessionStart
    """


hook.add_command(observe)

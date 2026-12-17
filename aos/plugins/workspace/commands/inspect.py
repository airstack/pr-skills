import click

from aos.core.context import emit

from ..local import Local


@click.command()
@click.argument("name", required=False)
@click.pass_obj
def inspect(ws, name):
    """Inspect the primary checkout or a named managed worktree.

    Example
      aos workspace inspect review
    """
    emit(Local(ws).inspect(name))

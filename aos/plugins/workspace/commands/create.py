import click

from aos.core.context import emit

from ..local import Local


@click.command()
@click.argument("name")
@click.option(
    "--base",
    default="HEAD",
    show_default=True,
    help="Local commit or ref to resolve once.",
)
@click.pass_obj
def create(ws, name, base):
    """Create an isolated, detached Git worktree with no dependency links.

    Example
      aos workspace create review --base origin/main
    """
    emit(Local(ws).create(name, base))

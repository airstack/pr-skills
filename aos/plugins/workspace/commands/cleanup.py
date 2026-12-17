import click

from aos.core.context import emit

from ..local import Local


@click.command()
@click.argument("name")
@click.option(
    "--yes",
    is_flag=True,
    help="Remove the clean, unchanged worktree after verification.",
)
@click.pass_obj
def cleanup(ws, name, yes):
    """Check cleanup safety. Removal requires explicit confirmation.

    Example
      aos workspace cleanup review --yes
    """
    emit(Local(ws).cleanup(name, yes))

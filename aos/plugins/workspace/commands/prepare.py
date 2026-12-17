import click

from aos.core.context import emit

from ..plans import Plans


@click.command()
@click.argument("name")
@click.pass_obj
def prepare(ws, name):
    """Check a managed tree for a clean start. Repository setup stays manual.

    Example
      aos workspace prepare review
    """
    result = Plans(ws).prepare(name)
    emit(result)
    if not result["clean_start"]:
        raise click.exceptions.Exit(1)

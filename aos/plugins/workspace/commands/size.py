import click

from aos.core.context import emit

from ..plans import Plans


@click.command()
@click.argument("name", required=False)
@click.option(
    "--warn-gib",
    default=50,
    type=click.IntRange(min=0),
    show_default=True,
    help="Warn at this allocated size. Zero disables warnings.",
)
@click.pass_obj
def size(ws, name, warn_gib):
    """Count disk blocks for managed trees or one named checkout.

    Example
      aos workspace size --warn-gib 10
    """
    result = Plans(ws).size(name, warn_gib)
    emit(result)

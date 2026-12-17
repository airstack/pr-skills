import click

from aos.core.context import emit

from ..plans import Plans


@click.command()
@click.option(
    "--days",
    default=7,
    show_default=True,
    type=click.IntRange(0, 36500),
    help="Age threshold for reviewing private scratch.",
)
@click.pass_obj
def prune(ws, days):
    """Preview cleanup candidates and old private scratch. Deletes nothing.

    Example
      aos workspace prune --days 14
    """
    result = Plans(ws).prune(days)
    emit(result)

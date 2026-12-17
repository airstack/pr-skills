import click

from ..store import local
from ._common import kind


@click.command()
@click.option("--kind", "category", type=kind, default="improve", show_default=True)
@click.option("--field", help="Read a front matter field instead of the path.")
@click.pass_obj
def last(workspace, category, field):
    """Print the newest report path or metadata field. Exit 1 if absent.

    Example
      aos reports last --kind analyze --field until
    """
    rows = local(workspace).load(category)
    if rows:
        value = rows[-1].fields.get(field) if field else rows[-1].path
        if value:
            click.echo(value)
            return
    raise click.exceptions.Exit(1)

import click

from aos.core.context import emit

from ..plans import Plans


@click.command()
@click.argument("name")
@click.argument("patterns", nargs=-1, required=True)
@click.pass_obj
def link(ws, name, patterns):
    """Preview untracked local files matching top-level globs. Creates no links.

    Example
      aos workspace link review '*.local.md'
    """
    result = Plans(ws).link(name, patterns)
    emit(result)

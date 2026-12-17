from pathlib import Path

import click

from aos.core.context import emit

from ._offline import check


@click.command()
@click.argument(
    "snapshot", type=click.Path(path_type=Path, exists=True, file_okay=False)
)
@click.pass_obj
def inventory(workspace, snapshot):
    """Check a copied state directory without changing the source.

    \b
    Example
      aos migration inventory /private/copy
    """
    from .. import inspect

    check(workspace)
    report = inspect(snapshot)
    emit(report)
    if report["blockers"]:
        raise click.exceptions.Exit(1)

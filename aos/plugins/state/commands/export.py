import click

from aos.core.context import emit
from aos.core.identity import OPERATOR


@click.command()
@click.option("--after", default="", help="Last resource key from the previous page.")
@click.option("--limit", type=click.IntRange(1, 100), default=50, show_default=True)
@click.pass_obj
def export(workspace, after, limit):
    """Read one page of current resources in key order as the local operator.

    A page is a local snapshot. Check revision before combining pages.

    \b
    Example
      aos state export --limit 10
    """
    if workspace.caller != OPERATOR:
        raise click.ClickException("operator required")
    with workspace.authority(readonly=workspace.managed) as authority:
        emit(authority.state.export(after, limit))

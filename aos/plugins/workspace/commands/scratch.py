import click

from aos.core.context import emit

from ..local import Local


@click.command()
@click.option("--pr", type=click.IntRange(1), help="Share files for this PR.")
@click.option("--issue", type=click.IntRange(1), help="Share files for this issue.")
@click.option("--lane", help="Share files for this lane.")
@click.option("--fleet", is_flag=True, help="Use the fleet supervisor directory.")
@click.pass_obj
def scratch(ws, **selectors):
    """Locate or create a private artifact directory. Defaults to the current seat.

    Example
      aos workspace scratch --issue 7
    """
    emit(Local(ws).scratch(**selectors))

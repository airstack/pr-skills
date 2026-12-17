import math
from pathlib import Path

import click

from aos.core.context import emit

from .. import projection


@click.command()
@click.option(
    "--ended-after",
    type=float,
    help="Omit executions ending before this Unix timestamp.",
)
@click.pass_obj
def status(workspace, ended_after):
    """Inspect one managed enrollment as the local operator.

    This returns private identifiers. Never post the raw JSON.

    Example
      aos --operator telemetry status --ended-after 1700000000
    """
    if not workspace.managed or workspace.receiver:
        raise click.UsageError("use --operator from an enrolled checkout")
    if ended_after is not None and not math.isfinite(ended_after):
        raise click.BadParameter("finite Unix time required")
    current = Path.cwd()
    checkout = next(
        (p for p in (current, *current.parents) if (p / ".git").exists()), current
    )
    emit(projection.status(checkout, ended_after, expected=workspace.root))

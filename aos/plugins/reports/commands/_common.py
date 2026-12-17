import click

from ..markdown import since
from ..store import KINDS


def parse_since(ctx, param, value):
    if not value:
        return None
    try:
        return since(value)
    except (ValueError, OverflowError) as exc:
        raise click.BadParameter("use 7d, 24h or an ISO timestamp") from exc


window = click.option(
    "--since",
    callback=parse_since,
    help="UTC time, date or relative age such as 12h or 3d.",
)
kind = click.Choice(KINDS)

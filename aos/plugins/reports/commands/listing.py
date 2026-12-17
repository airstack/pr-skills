import click

from ..markdown import TAGGED
from ..store import local
from ._common import kind, window


@click.command("list")
@click.option("--kind", "category", type=kind, default="sessions", show_default=True)
@click.option("--role")
@window
@click.option(
    "-n",
    type=click.IntRange(0),
    default=0,
    help="Show the newest N paths. The count covers all matches.",
)
@click.pass_obj
def listing(workspace, category, role, since, n):
    """List local reports in chronological order.

    Example
      aos reports list --role pr-coordinator --since 24h -n 5
    """
    rows = local(workspace).load(category, since, role)
    for row in rows[-n:]:
        cells = [
            f"{row.date:%Y-%m-%dT%H:%MZ}",
            row.fields.get("role", category),
            row.fields.get("lane", ""),
            str(row.path),
        ]
        if category == "sessions":
            cells.extend(f"{name.lower()}={len(row.bullets(name))}" for name in TAGGED)
        click.echo("REPORT|" + "|".join(cells))
    click.echo(f"COUNT|{len(rows)}")

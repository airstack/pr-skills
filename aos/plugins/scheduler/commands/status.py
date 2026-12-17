import click

from aos.core.cli_fields import command

status = command(
    "scheduler.status",
    "Inspect the current assignment of OWNER.",
    "--as o o1 scheduler status o",
    click.argument("owner"),
)

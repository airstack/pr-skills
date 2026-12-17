import click

from aos.core.cli_fields import command

status = command(
    "decision.status",
    "Read decision ID with deadline and response state.",
    "--as o o1 decision status ID",
    click.argument("id"),
)

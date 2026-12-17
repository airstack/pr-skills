import click

from aos.core.cli_fields import command

status = command(
    "seat.status",
    "Inspect the active execution, supervisor and freeze state of SEAT.",
    "seat status d",
    click.argument("seat"),
)

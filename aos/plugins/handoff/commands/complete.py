import click

from aos.core.cli_fields import command, required

complete = command(
    "handoff.complete",
    "Unfreeze SEAT after the successor attests to the current inventory.",
    "--as d d1 handoff complete o transfer7 --successor o2",
    click.argument("seat"),
    click.argument("transfer"),
    required("successor", "Attested execution ID."),
)

import click

from aos.core.cli_fields import command, required

begin = command(
    "handoff.begin",
    "Freeze SEAT and its descendants under a fresh TRANSFER ID.",
    "--as d d1 handoff begin o transfer7 --execution o1 --reason rollover",
    click.argument("seat"),
    click.argument("transfer"),
    required("execution", "Exact execution ID."),
    required("reason", "Why this seat needs a replacement."),
)

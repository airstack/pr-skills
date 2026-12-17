import click

from aos.core.cli_fields import command

abort = command(
    "handoff.abort",
    "Cancel TRANSFER before the original receiver is fenced.",
    "--as d d1 handoff abort o transfer7",
    click.argument("seat"),
    click.argument("transfer"),
)

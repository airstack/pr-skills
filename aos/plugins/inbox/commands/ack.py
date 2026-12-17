import click

from aos.core.cli_fields import command

ack = command(
    "inbox.ack",
    "Acknowledge 1–32 distinct message IDs after reading them.",
    "--as o o1 inbox ack note7 note8",
    click.argument("messages", nargs=-1, required=True),
)

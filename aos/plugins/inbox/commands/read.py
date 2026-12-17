import click

from aos.core.cli_fields import command

read = command(
    "inbox.read",
    "Read MESSAGE privately and record that this execution saw it.",
    "inbox read note7",
    click.argument("message"),
)

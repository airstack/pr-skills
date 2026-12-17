import click

from aos.core.cli_fields import command

cancel = command(
    "inbox.cancel",
    "Cancel a transient MESSAGE you published.",
    "inbox cancel note7",
    click.argument("message"),
)

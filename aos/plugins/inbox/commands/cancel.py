import click

from aos.core.cli_fields import command

cancel = command(
    "inbox.cancel",
    "Cancel a transient MESSAGE you published.",
    "--as d d1 inbox cancel note7",
    click.argument("message"),
)

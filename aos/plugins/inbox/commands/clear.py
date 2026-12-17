import click

from aos.core.cli_fields import command

clear = command(
    "inbox.clear",
    "Clear a keyed MESSAGE you published.",
    "--as d d1 inbox clear note7",
    click.argument("message"),
)

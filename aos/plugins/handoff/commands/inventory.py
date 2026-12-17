import click

from aos.core.cli_fields import command

inventory = command(
    "handoff.inventory",
    "Inspect obligations and the snapshot digest for SEAT.",
    "--as d d1 handoff inventory o",
    click.argument("seat"),
    click.option(
        "--after", default="", help="Page cursor from the preceding inventory."
    ),
)

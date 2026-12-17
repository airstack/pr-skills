import click

from aos.core.cli_fields import command, number

preview = command(
    "retention.preview",
    "Inspect bounded cleanup of retired seats or a landed PR.",
    "retention preview --seat old",
    number("pr", "Confirmed landed PR to compact."),
    click.option(
        "--seat",
        "seats",
        multiple=True,
        help="Retired seat ID. Repeat for up to 16 seats.",
    ),
)

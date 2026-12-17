import click

from aos.core.cli_fields import command, number, required

apply = command(
    "retention.apply",
    "Apply exactly the cleanup returned by preview.",
    "retention apply --seat old --digest DIGEST",
    number("pr", "Confirmed landed PR to compact."),
    click.option(
        "--seat",
        "seats",
        multiple=True,
        help="Retired seat ID. Repeat for up to 16 seats.",
    ),
    required("digest", "Digest from the matching retention preview."),
)

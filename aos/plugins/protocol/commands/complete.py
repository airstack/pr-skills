import click

from aos.core.cli_fields import command, number, required

complete = command(
    "protocol.complete",
    "Record the completed protocol read for this execution.",
    "--as o o1 protocol complete --generation 1 --digest 0123456789abcdef0123456789abcdef01234567",
    number("generation", "Current protocol generation.", required=True),
    required("digest", "40-character hexadecimal digest of the completed reads."),
    click.option(
        "--page", "pages", multiple=True, help="One digest per required page, in order."
    ),
)

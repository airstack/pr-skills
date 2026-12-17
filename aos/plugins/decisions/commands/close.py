import click

from aos.core.cli_fields import command, required

close = command(
    "decision.close",
    "Close decision ID after the requester resolves it.",
    "--as o o1 decision close ID --ref issue/42",
    click.argument("id"),
    required("ref", "Short evidence reference, such as issue/42."),
)

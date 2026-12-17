import click

from aos.core.cli_fields import command, required

attest = command(
    "handoff.attest",
    "Attest that the replacement has inspected the current inventory.",
    "--as o o2 handoff attest o transfer7 --snapshot DIGEST",
    click.argument("seat"),
    click.argument("transfer"),
    required("snapshot", "Current inventory digest."),
)

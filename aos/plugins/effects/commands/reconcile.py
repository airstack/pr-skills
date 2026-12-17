import click

from aos.core.cli_fields import command, number, required

reconcile = command(
    "effect.reconcile",
    "Confirm the destination outcome for one manual attempt. Managed writes use their provider.",
    "--as d d1 effect reconcile KEY --attempt 1 --outcome done --evidence thread-42",
    click.argument("key"),
    number("attempt", "Exact attempt number.", required=True),
    required(
        "outcome", "What the destination proves.", type=click.Choice(["done", "absent"])
    ),
    required("evidence", "Reference proving shutdown or the destination result."),
)

import click

from aos.core.cli_fields import NUMBER, command

incident = command(
    "landing.incident",
    "Restrict merges to the main repair issue, or clear the exact incident.",
    "landing incident 42 --active --after-revision 0",
    click.argument("issue", type=NUMBER),
    click.option("--active/--clear", required=True, default=None),
    click.option(
        "--after-revision",
        type=click.IntRange(0, 2**63 - 2),
        required=True,
        help="Revision from landing ready.",
    ),
)

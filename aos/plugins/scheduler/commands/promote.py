import click

from aos.core.cli_fields import NUMBER, command

from ._fields import assignment

promote = command(
    "scheduler.promote",
    "Authorize landing for the same dispatched build owner. Repeat --pr for every assigned PR. Review and landing checks still apply.",
    "--as c c1 scheduler promote o --request task7 --pr 7",
    *assignment(),
    click.option(
        "--pr",
        "prs",
        type=NUMBER,
        multiple=True,
        required=True,
        help="Exact assignment PR. Repeat for each.",
    ),
)

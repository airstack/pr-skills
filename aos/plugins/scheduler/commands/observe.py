import click

from aos.core.cli_fields import NUMBER, command, number, required

from ._fields import subjects

observe = command(
    "scheduler.observe",
    "Offline only. Record one simulated PR in a workspace without a forge source.",
    "scheduler observe 7 --state open --head aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa --branch feature --generation 1 --issue 42",
    click.argument("pr", type=NUMBER),
    required(
        "state", "Observed PR state.", type=click.Choice(["open", "closed", "merged"])
    ),
    required("head", "40-character commit SHA."),
    required("branch", "Observed source branch."),
    number(
        "generation", "Monotonically increasing observation generation.", required=True
    ),
    *subjects(include_pr=False),
)

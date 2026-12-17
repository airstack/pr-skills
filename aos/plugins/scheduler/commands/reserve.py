import click

from aos.core.cli_fields import command, required

from ._fields import assignment, subjects

reserve = command(
    "scheduler.reserve",
    "Reserve the work for OWNER with explicit terminal permission.",
    "--as d d1 scheduler reserve o --request task7 --terminal land --pr 7",
    *assignment(),
    required(
        "terminal",
        "Furthest action the owner may take.",
        type=click.Choice(["review", "build", "land"]),
    ),
    *subjects(),
)

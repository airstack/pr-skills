import click

from aos.core.cli_fields import command, number, required

answer = command(
    "decision.answer",
    "Answer or abstain on the named decision ID.",
    "--as r r1 decision answer ID --kind ruling --revision 1 --ref issue/42",
    click.argument("id"),
    required(
        "kind",
        "Advice is optional. An open ruling blocks landing.",
        type=click.Choice(["advice", "ruling"]),
    ),
    number("revision", "Question revision.", required=True),
    required("ref", "Short evidence reference, such as issue/42."),
    click.option(
        "--abstain", is_flag=True, help="Record an abstention instead of a decision."
    ),
)

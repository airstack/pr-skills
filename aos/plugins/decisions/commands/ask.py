import click

from aos.core.cli_fields import command, number, required

ask = command(
    "decision.ask",
    "Ask the assigned ruler a versioned QUESTION about one PR or issue.",
    "--as o o1 decision ask safety --owner o --ruler r --kind ruling --revision 1 --issue 42 --ref issue/42",
    click.argument("question"),
    required("owner", "Owning seat."),
    required("ruler", "Assigned ruler seat."),
    required(
        "kind",
        "Advice is optional. An open ruling blocks landing.",
        type=click.Choice(["advice", "ruling"]),
    ),
    number("revision", "Question revision.", required=True),
    required("ref", "Short evidence reference, such as issue/42."),
    number("pr", "Assigned PR number. Include --head."),
    number("issue", "Assigned issue number."),
    click.option("--head", help="Exact PR head SHA."),
    click.option(
        "--seconds",
        type=click.IntRange(1, 86400),
        default=600,
        show_default=True,
        help="Reply deadline in seconds.",
    ),
)

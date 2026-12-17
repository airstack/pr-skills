import click

from aos.core.cli_fields import NUMBER, command, required

withdraw = command(
    "landing.withdraw",
    "Withdraw the queued head before a merger claims it.",
    "landing withdraw 7 --head HEAD --plan PLAN",
    click.argument("pr", type=NUMBER),
    required("head", "Exact queued head SHA."),
    required("plan", "Exact approved plan ID."),
)

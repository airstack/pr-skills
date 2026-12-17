import click

from aos.core.cli_fields import command

receive = command(
    "scheduler.receive",
    "Acknowledge the referral identified by REQUEST. Only the director may receive it.",
    "--as d d1 scheduler receive rq7",
    click.argument("request"),
)

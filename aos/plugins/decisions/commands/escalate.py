import click

from aos.core.cli_fields import command, required

escalate = command(
    "decision.escalate",
    "Record the requester's escalation of decision ID.",
    "--as o o1 decision escalate ID --ref issue/42",
    click.argument("id"),
    required("ref", "Short evidence reference, such as issue/42."),
)

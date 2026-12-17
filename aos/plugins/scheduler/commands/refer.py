import click

from aos.core.cli_fields import command, required

from ._fields import subjects

refer = command(
    "scheduler.refer",
    "Send REQUEST to the incumbent director with a short evidence reference.",
    "scheduler refer rq7 --reference brief-7 --pr 7",
    click.argument("request"),
    required("reference", "Short evidence ID."),
    *subjects(),
)

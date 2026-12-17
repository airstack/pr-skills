import click

from aos.core.cli_fields import command, required, routing

continue_ = command(
    "seat.continue",
    "Resume a stopped SEAT with a fresh execution and route.",
    "--as d d1 seat continue o --previous o1 --execution o2 --route t3:new --routing-verified",
    click.argument("seat"),
    required("previous", "Stopped execution being replaced."),
    required("execution", "Exact execution ID."),
    *routing(mandatory=True),
)

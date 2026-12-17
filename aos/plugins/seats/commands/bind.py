from typing import get_args

import click

from aos.core.cli_fields import command, required, routing, scope
from aos.plugins.seats import Role

bind = command(
    "seat.bind",
    "Bind SEAT to one execution. Only an operator can create a root.",
    "seat bind d --role director --identity lead --execution d1 --route t3:abc --routing-verified",
    click.argument("seat"),
    required("execution", "Exact execution ID."),
    required("role", "Seat role.", type=click.Choice(get_args(Role))),
    click.option(
        "--profile",
        type=click.Choice(["security-reader"]),
        help="Assign the security protocol to a reviewer.",
    ),
    required("identity", "Stable identity used for review independence."),
    click.option("--parent", help="Supervising seat for a child."),
    *scope(),
    *routing(),
    click.option(
        "--harness",
        type=click.Choice(["claude", "codex"]),
        help="Provider of the verified native ID.",
    ),
    click.option(
        "--native", help="Claude session or Codex thread ID for this execution only."
    ),
    click.option("--model", help="Canonical assigned model ID."),
    click.option("--effort", help="Approved effort."),
)

import re
import sys

import click

from aos.core.cli_fields import command


def claim(params):
    """Never put the private handoff claim on argv or include it in errors."""
    if click.get_current_context().args or sys.stdin.isatty():
        raise click.UsageError("Pipe the private claim on stdin.")
    raw = sys.stdin.buffer.read(67)
    if not re.fullmatch(rb"[0-9a-f]{64}(?:\r?\n)?", raw):
        raise click.UsageError(
            "Expected one private 64-character hexadecimal claim on stdin."
        )
    params["claim"] = raw.strip().decode("ascii")


bind = command(
    "handoff.bind",
    "Bind the reserved successor. Read exactly one private claim from stdin.",
    "--as o o2 handoff bind o transfer7 < private-claim",
    click.argument("seat"),
    click.argument("transfer"),
    prepare=claim,
    allow_extra_args=True,
)

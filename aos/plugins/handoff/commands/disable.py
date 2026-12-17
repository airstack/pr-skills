import click

from aos.core.cli_fields import command, required, routing


def receivers(params):
    for key in ("lost", "survivors"):
        pairs = params[key]
        params[key] = dict(pairs)
        if len(params[key]) != len(pairs):
            raise click.UsageError("Name each child seat once.")
    if params["lost"].keys() & params["survivors"].keys():
        raise click.UsageError("A surviving child cannot also be lost.")


disable = command(
    "handoff.disable",
    "Fence a stopped receiver. Classify each active child as surviving or lost.",
    "--as d d1 handoff disable o transfer7 --execution o1 --evidence stopped --receiver-disabled --successor o2 --route t3:new --routing-verified --claim-sha256 DIGEST",
    click.argument("seat"),
    click.argument("transfer"),
    required("execution", "Exact execution ID."),
    required("evidence", "Reference proving shutdown or the destination result."),
    click.option(
        "--receiver-disabled",
        is_flag=True,
        required=True,
        help="Confirm receiver shutdown and cancellation of old waits.",
    ),
    required("successor", "New execution ID."),
    *routing(mandatory=True),
    required("claim-sha256", "SHA-256 hex digest of the private ASCII claim."),
    click.option(
        "--survivor",
        "survivors",
        multiple=True,
        nargs=2,
        metavar="SEAT EXECUTION",
        help="Repeat for each surviving child.",
    ),
    click.option(
        "--lost",
        multiple=True,
        nargs=2,
        metavar="SEAT EXECUTION",
        help="Repeat for each stopped child.",
    ),
    click.option("--model", help="Canonical assigned model ID."),
    click.option("--effort", help="Approved effort."),
    prepare=receivers,
)

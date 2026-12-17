import click

from aos.core.cli_fields import command, required

retire = command(
    "seat.retire",
    "Retire your direct child SEAT after confirmed shutdown. Stop its children first.",
    "--as d d1 seat retire o --execution o1 --evidence stopped-7",
    click.argument("seat"),
    required("execution", "Exact execution ID."),
    click.option(
        "--release-request",
        help="As assignment supervisor, release this exact owner assignment as part of retirement. Reconcile external work first.",
    ),
    click.option(
        "--evidence", help="Shutdown proof reference. Required in an enrolled checkout."
    ),
)

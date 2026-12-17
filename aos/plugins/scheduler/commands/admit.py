import click

from aos.core.cli_fields import command

from ._fields import subjects

admit = command(
    "scheduler.admit",
    "Check how to route work before opening a root or referring it to the director.",
    "scheduler admit item --issue 42",
    click.argument(
        "kind", type=click.Choice(["director", "queue", "item", "merge", "status"])
    ),
    *subjects(),
)

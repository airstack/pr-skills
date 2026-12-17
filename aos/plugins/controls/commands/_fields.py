from typing import get_args

import click

from aos.core.cli_fields import scope
from aos.plugins.controls import Control


def fields():
    return (
        click.argument("token"),
        *scope(seat=True),
        click.option(
            "--action",
            type=click.Choice(get_args(Control.__annotations__["action"])),
            default="all",
            show_default=True,
            help="Restrict the hold to this action.",
        ),
        click.option(
            "--round",
            "intent_round",
            help="Name a deliberate new hold cycle. Reuse the same value for retries.",
        ),
    )

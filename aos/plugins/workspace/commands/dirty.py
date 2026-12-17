import os

import click

from aos.core.context import emit

from ..plans import Plans


@click.command()
@click.option(
    "--base-branch",
    default=lambda: os.getenv("AOS_BASE_BRANCH") or "main",
    show_default="AOS_BASE_BRANCH or main",
    help="Expected primary branch.",
)
@click.option(
    "--max",
    "limit",
    default=10,
    show_default=True,
    type=click.IntRange(0, 1000),
    help="Maximum paths per list of changed files or suspicious dependency links.",
)
@click.pass_obj
def dirty(ws, base_branch, limit):
    """Check the primary branch, changed paths and dependency links. Exit 1 on findings.

    Example
      aos workspace dirty --max 5
    """
    result = Plans(ws).dirty(base_branch, limit)
    emit(result)
    if result["dirty"]:
        raise click.exceptions.Exit(1)

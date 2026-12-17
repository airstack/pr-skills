from pathlib import Path

import click

from ..store import local


@click.command()
@click.argument("path", type=click.Path(path_type=Path))
@click.pass_obj
def check(workspace, path):
    """Check one session report for required headings and tagged notes.

    Example
      aos reports check "$report"
    """
    problems = local(workspace).read(path).problems()
    for error in problems:
        click.echo(f"PROBLEM|{error}")
    if problems:
        click.echo(f"CHECK|{len(problems)} problem(s)")
        raise click.exceptions.Exit(1)
    click.echo("CHECK|ok")

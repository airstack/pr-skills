import os

import click

from ..store import local, origin, role_name


@click.command()
@click.option("--role", help="Defaults to the bound seat role.")
@click.pass_obj
def required(workspace, role):
    """Print yes and exit 0 for a required role. Otherwise print no and exit 1.

    Example
      aos reports required --role pr-director
    """
    if not role:
        role = (
            origin(workspace)["role"]
            if workspace.receiver
            else os.environ.get("AOS_SKILL")
        )
    if role and role_name(role) in local(workspace).required:
        click.echo("yes")
    else:
        click.echo("no")
        raise click.exceptions.Exit(1)

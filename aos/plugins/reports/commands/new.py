import click

from aos.core.api import Refused

from ..store import local, origin, role_name


@click.command()
@click.option("--role", help="Must agree with the bound seat.")
@click.option("--lane", help="Must agree with the assigned lane.")
@click.option("--title", default="", help="One short line describing the session.")
@click.pass_obj
def new(workspace, role, lane, title):
    """Create a local session report skeleton and print its path.

    Example
      aos --as d d1 reports new --role pr-director
    """
    fields = origin(workspace)
    if role and role_name(role) != fields["role"] or lane and lane != fields["lane"]:
        raise Refused("reports.wrong_scope")
    click.echo(local(workspace).new(fields, title))

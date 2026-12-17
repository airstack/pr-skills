import click

from aos.core.context import emit
from aos.core.enrollment import host


@click.command()
@click.pass_obj
def enroll(workspace):
    """Create or verify a host ID outside the fleet store.

    Example
      aos host enroll
    """
    if workspace.receiver:
        raise click.ClickException("operator required")
    emit({"host": host(create=True)})

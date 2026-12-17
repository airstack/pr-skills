import click

from aos.core.context import deliver


@click.command()
@click.pass_obj
def whoami(workspace):
    """Verify the bound seat and show its role, supervisor, lane and execution.

    Example
      aos --as d d1 seat whoami
    """
    if not workspace.receiver:
        raise click.ClickException("No seat binding. Use the dispatch environment.")
    with workspace.authority(readonly=True) as authority:
        deliver(authority.call("seat.status", {"seat": workspace.receiver.seat}))

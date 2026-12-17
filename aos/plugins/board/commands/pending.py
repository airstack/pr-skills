import click

from aos.core.context import deliver


@click.command()
@click.pass_obj
def pending(workspace):
    """List interrupted directives and lane reports with their original publishers.

    Example
      aos --operator board pending
    """
    if workspace.receiver:
        raise click.UsageError("use --operator")
    with workspace.authority(readonly=True) as authority:
        deliver(authority.provider_call("board.outstanding", {}))

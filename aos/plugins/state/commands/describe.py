import click

from aos.core.context import emit


@click.command()
@click.pass_obj
def describe(workspace):
    """Initialize or describe this workspace's authority and writer pin.

    \b
    Example
      aos state describe
    """
    with workspace.authority(readonly=workspace.managed) as authority:
        emit(authority.state.describe())

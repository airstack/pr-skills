import click

from aos.core.context import deliver, emit

from .. import instructions, load, role_name


@click.command()
@click.argument("role")
@click.pass_obj
def files(workspace, role):
    """Read the required pages and print the bound completion command.

    Example
      aos protocol files pr-merger
    """
    if workspace.managed and not workspace.receiver:
        name = role_name(role)
        emit(instructions(name, load(workspace.root, name)))
        return
    with workspace.authority(readonly=True) as authority:
        deliver(authority.call("protocol.files", {"role": role}))

import click

from aos.core.context import deliver

from ._common import NUMBER


@click.command()
@click.argument("issue", type=NUMBER)
@click.pass_obj
def inspect(workspace, issue):
    """Inspect a local reservation and the last observed open PR links.

    Example
      aos issue inspect 42
    """
    with workspace.authority() as authority:
        deliver(authority.call("issue.inspect", {"issue": issue}))

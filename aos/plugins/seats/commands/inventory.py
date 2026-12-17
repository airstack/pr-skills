import click

from aos.core.context import deliver

from ..inventory import public_inventory


@click.command()
@click.option("--lane", help="Limit results to this lane within your subtree.")
@click.option("--retired", is_flag=True, help="Include detached, retired seats.")
@click.option("--after", help="Continue after this page's last seat ID.")
@click.pass_obj
def inventory(workspace, **params):
    """List up to 32 receivers, assignment requests and applicable pauses.

    Example
      aos seat inventory --lane deploy
    """
    with workspace.authority(readonly=True) as authority:
        result = authority.call("seat.inventory", params)
        if workspace.observer and not result.exit_code:
            result.data.update(public_inventory(result.data))
        deliver(result)

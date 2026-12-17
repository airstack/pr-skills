import click

from aos.core.context import deliver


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
        deliver(authority.call("seat.inventory", params))

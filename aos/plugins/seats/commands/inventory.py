import click

from aos.core.context import deliver

from ..inventory import public_inventory


@click.command()
@click.option("--lane", help="Limit results to this lane within your subtree.")
@click.option("--retired", is_flag=True, help="Include detached, retired seats.")
@click.option("--after", help="Continue after this page's last seat ID.")
@click.option(
    "--live", is_flag=True, help="Check this page of registered receivers in T3."
)
@click.pass_obj
def inventory(workspace, live, **params):
    """List up to 32 receivers, assignment requests and applicable pauses.

    Example
      aos seat inventory --lane deploy
    """
    with workspace.authority(readonly=True) as authority:
        result = authority.call("seat.inventory", params)
        if not result.exit_code:
            observations = []
            if live and workspace.managed:
                from aos.plugins.threads.receivers import receivers

                observations = receivers(authority, result.data["seats"])
            if workspace.observer:
                result.data.update(public_inventory(result.data))
            for row, observation in zip(result.data["seats"], observations):
                row["receiver"] = observation["receiver"]
        deliver(result)

import click

from ._wait import run


@click.command()
@click.argument("scope", required=False)
@click.option(
    "--timeout",
    type=click.FloatRange(0, 86400),
    default=1800.0,
    show_default=True,
    metavar="SECONDS",
    help="Return a manual check reminder if no notification arrives.",
)
@click.pass_obj
def watch(workspace, scope, timeout):
    """Arm a bounded background wait for a seat, lane or PR.

    Omit SCOPE for your seat and assigned coordinator lane.
    One shared watcher starts automatically. On timeout check the source
    and inspect watcher status. A notification stays pending until ack.

    \b
    Example
      aos watch pr/7 --timeout 30
    """
    return run(workspace, scope, timeout, background=True)

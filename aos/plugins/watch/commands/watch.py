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
@click.option(
    "--unified/--no-unified",
    default=None,
    help="Override the local wait mode for this invocation.",
)
@click.option(
    "--batch", type=click.IntRange(0, 86400), help="Normal mail window in seconds."
)
@click.option(
    "--low-batch",
    type=click.IntRange(0, 86400),
    help="Low priority mail window in seconds.",
)
@click.option(
    "--fallback/--no-fallback",
    default=None,
    help="Warn if an observation source stays unhealthy.",
)
@click.option(
    "--fallback-after",
    type=click.IntRange(1, 86400),
    help="Seconds until a degraded source warning.",
)
@click.pass_obj
def watch(workspace, scope, timeout, **options):
    """Arm a bounded background wait for a seat, lane or PR.

    Omit SCOPE for your seat and assigned coordinator lane.
    One shared watcher starts automatically. On timeout check the source
    and inspect watcher status. A notification stays pending until ack.

    \b
    Example
      aos watch pr/7 --timeout 30
    """
    return run(workspace, scope, timeout, background=True, **options)

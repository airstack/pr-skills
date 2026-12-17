import click

from aos.core.context import deliver


@click.group()
def quiet():
    """Configure fleet-wide inactivity alerts.

    Example
      aos --repo-root . --operator quiet on --minutes 30
    """


@quiet.command()
@click.option(
    "--minutes",
    type=click.IntRange(5, 1440),
    required=True,
    help="Base interval for fleet quiet and individual stalls.",
)
@click.pass_obj
def on(workspace, minutes):
    """Enable fleet quiet alerts for runnable work.

    Example
      aos quiet on --minutes 20
    """
    with workspace.authority() as authority:
        deliver(authority.call("supervision.quiet", {"minutes": minutes}))


@quiet.command()
@click.pass_obj
def off(workspace):
    """Disable fleet quiet alerts. Seat stalls still use 30 minutes.

    Example
      aos quiet off
    """
    with workspace.authority() as authority:
        deliver(authority.call("supervision.quiet", {"minutes": None}))


@quiet.command()
@click.pass_obj
def status(workspace):
    """Show the current policy and stalled work without starting a service.

    Example
      aos quiet status
    """
    with workspace.authority(readonly=True) as authority:
        deliver(authority.call("supervision.health", {}))

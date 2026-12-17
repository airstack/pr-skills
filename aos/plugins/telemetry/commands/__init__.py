import click

from .events import events
from .status import status


@click.group()
def telemetry():
    """Read the local pr-telemetry API 1 view. Native identifiers are private.

    Example
      aos --operator telemetry status
    """


telemetry.add_command(status)
telemetry.add_command(events)
commands = (telemetry,)

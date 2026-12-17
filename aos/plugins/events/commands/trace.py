import click

from ._store import history


@click.command()
@click.argument("event_id", type=click.UUID)
@click.pass_obj
def trace(workspace, event_id):
    """Show the retained chain that shares the event's root.

    Missing lists parent IDs that history no longer holds.

    \b
    Example
      aos events trace 01940800-0000-7000-8000-000000000003
    """
    with history(workspace) as (log, result):
        result.update(log.trace(str(event_id)))

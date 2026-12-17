import click

from ._operator import cutover


@click.command()
@cutover
def rollback(workspace, checkout, boundary):
    """Restore the paused v0.8.5 authority before promotion seals the fence.

    Example
      aos --repo-root . --operator migration rollback BACKUP --expect DIGEST --receivers-stopped --confirm-cutover
    """
    boundary.rollback()
    return {"phase": "rolled_back", "digest": boundary.digest}

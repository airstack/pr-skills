import click

from ._operator import cutover


@click.command()
@cutover
def fence(workspace, checkout, boundary):
    """Replace the paused v0.8.5 authority with a reversible writer fence.

    Example
      aos --repo-root . --operator migration fence BACKUP --expect DIGEST --receivers-stopped --confirm-cutover
    """
    from ..operator import prepare

    return prepare(boundary)

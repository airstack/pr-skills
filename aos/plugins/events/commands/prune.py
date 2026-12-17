import click

from ._store import history


@click.command()
@click.option("--older-than-hours", type=click.FloatRange(0), help="Default 24.")
@click.option("--max-bytes", type=click.IntRange(0), help="Default 128 MiB.")
@click.pass_obj
def prune(workspace, older_than_hours, max_bytes):
    """Delete old or excess events and reclaim disk space.

    Cursors before the pruned range become stale.

    \b
    Example
      aos events prune --older-than-hours 6
    """
    with history(workspace) as (log, result):
        result["pruned"] = log.prune(older_than_hours, max_bytes)

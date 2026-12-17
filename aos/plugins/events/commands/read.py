import click

from ._store import history


@click.command()
@click.option("--after", metavar="CURSOR", help="Cursor from the previous page.")
@click.option("--limit", default=100, show_default=True, type=click.IntRange(1, 1000))
@click.option("--fleet", type=click.UUID, help="Only this fleet.")
@click.option("--epoch", type=int, help="Only this epoch.")
@click.option("--producer", type=click.UUID, help="Only this producer.")
@click.pass_obj
def read(workspace, after, limit, fleet, epoch, producer):
    """Page retained events in append order.

    Pass the returned cursor as --after with the same filters. Gaps list
    known losses. A stale cursor fails after a clear or prune.

    \b
    Example
      aos events read --limit 50 --after CURSOR
    """
    with history(workspace) as (log, result):
        result.update(
            log.read(
                after,
                limit,
                fleet=fleet and str(fleet),
                epoch=epoch,
                producer=producer and str(producer),
            )
        )

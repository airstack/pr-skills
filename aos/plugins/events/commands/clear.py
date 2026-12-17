import click

from ._store import history


@click.command()
@click.option("--yes", is_flag=True, help="Required. Confirms the clear.")
@click.pass_obj
def clear(workspace, yes):
    """Delete all diagnostic history and invalidate every cursor.

    Delivery state is not affected.

    \b
    Example
      aos events clear --yes
    """
    if not yes:
        raise click.UsageError("pass --yes to clear history")
    with history(workspace) as (log, result):
        log.clear()
        result["cleared"] = True

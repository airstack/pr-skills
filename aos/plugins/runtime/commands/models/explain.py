import click

from ._common import policy_options, submit


@click.command()
@policy_options
@click.option("--pr", type=click.IntRange(1))
@click.pass_obj
def explain(workspace, **params):
    """Show choices, exclusions, overrides and compaction thresholds without recording a pick.

    Example
      aos fleet models explain director
    """
    submit(workspace, "explain", **params)

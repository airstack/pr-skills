from time import time_ns

import click

from aos.core.activity import summary

from ._store import history


@click.command()
@click.option("--hours", type=click.IntRange(1, 168), default=24, show_default=True)
@click.option("--after", help="Continue from an events or activity cursor.")
@click.pass_obj
def activity(workspace, hours, after):
    """Summarize retained diagnostics by command, outcome and latency.

    Each page scans up to 50,000 records. A gap or missing event cannot
    prove inactivity. For live fleet state use project status.

    Example
      aos --operator activity --hours 6
    """
    with history(workspace) as (log, result):
        result.update(summary(log, time_ns() // 1000000 - hours * 3600000, after))

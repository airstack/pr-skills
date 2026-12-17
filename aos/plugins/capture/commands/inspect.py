from pathlib import Path

import click

from aos.core.context import emit

from ..metrics import profile as measure
from ..reader import records
from ..report import summarize


@click.command("inspect")
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--profile",
    is_flag=True,
    help="Include route mix, exit counts, bytes and lock timings in nanoseconds.",
)
def inspect_capture(path, profile):
    """Summarize a stopped capture without opening a workspace.

    PATH can be a JSONL file or a recorder directory. Missing exits remain
    unknown. Counts describe possible notifications, not actual seat wakes.

    \b
    Example
      aos inspect tests/fixtures/synthetic.jsonl
    """
    try:
        rows = records(path)
        if profile:
            rows = list(rows)
            emit({**summarize(rows), "profile": measure(rows)})
        else:
            emit(summarize(rows))
    except OSError as exc:
        raise click.ClickException(str(exc)) from exc

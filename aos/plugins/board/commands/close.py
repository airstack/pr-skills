import click

from ._edit import options, run


@click.command()
@options()
@click.option(
    "--report-file",
    "file",
    required=True,
    type=click.File("r", encoding="utf-8"),
    help="Final report as Markdown.",
)
@click.pass_obj
def close(workspace, **kwargs):
    """Publish a final report and close the current board.

    Example
      aos board close 42 --expect VERSION --intent stop-1 --report-file report.md --publish
    """
    run(workspace, "close", **kwargs)

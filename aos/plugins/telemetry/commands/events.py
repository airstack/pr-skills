import click

from aos.core.context import emit

from ..adapter import outbox


@click.command()
@click.option("--after", type=click.IntRange(0), default=0, show_default=True)
@click.option("--max-bytes", type=click.IntRange(1), default=1048576, show_default=True)
@click.pass_obj
def events(workspace, after, max_bytes):
    """Check API 1 outbox availability. For diagnostics use events read.

    Example
      aos --operator telemetry events --after 0
    """
    if not workspace.managed or workspace.receiver:
        raise click.UsageError("use --operator from an enrolled checkout")
    code, result = outbox(after, max_bytes)
    emit(result)
    if code:
        raise click.exceptions.Exit(code)

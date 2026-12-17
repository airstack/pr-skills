import subprocess
from pathlib import Path

import click

from aos.core.context import emit
from aos.plugins.workspace.local import Local


@click.command()
@click.argument("signoff", required=False)
@click.argument("merged", required=False)
@click.option(
    "--scope", metavar="HEAD", help="List paths that conflict if HEAD merges the base."
)
@click.option("--base", required=True, help="The PR's own base ref, present locally.")
@click.option(
    "--out",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write both diffs for READ paths to a new private file.",
)
@click.pass_obj
def resolution(ws, signoff, merged, scope, base, out):
    """Check hand edits in a local resolution merge. Advisory only.

    Use SIGNOFF MERGED to verify a two-parent merge, or --scope HEAD
    to locate conflicts before resolving them. No fetch or checkout.

    Example
      aos pr resolution --scope HEAD --base origin/main
      aos pr resolution SIGNOFF MERGED --base origin/main --out review.diff
    """
    from ..resolution import inspect

    if scope is not None:
        if not scope or signoff is not None or out is not None:
            raise click.UsageError(
                "--scope takes one head, no positional refs or --out."
            )
    elif not (signoff and merged):
        raise click.UsageError("Supply SIGNOFF MERGED or --scope HEAD.")
    repo = Local(ws).primary() if ws and ws.managed else Path.cwd()
    try:
        result = inspect(repo, scope or signoff, base, merged, out)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise click.UsageError(str(exc)) from exc
    emit(result)
    if result["result"] == "STOP":
        raise click.exceptions.Exit(1)

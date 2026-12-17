from functools import wraps
from pathlib import Path

import click

from aos.core.context import emit


def cutover(fn):
    @click.argument(
        "backup", type=click.Path(path_type=Path, exists=True, file_okay=False)
    )
    @click.option(
        "--expect", required=True, help="Exact SHA-256 from migration inventory."
    )
    @click.option(
        "--receivers-stopped",
        is_flag=True,
        required=True,
        help="Confirm all writers, receivers and schedules have stopped.",
    )
    @click.option(
        "--confirm-cutover",
        is_flag=True,
        required=True,
        help="Authorize this migration step in the primary checkout.",
    )
    @click.pass_context
    @wraps(fn)
    def invoke(ctx, backup, expect, receivers_stopped, confirm_cutover, **options):
        from ..operator import checked, target

        root = ctx.find_root()
        if not root.params.get("operator"):
            raise click.UsageError(
                "an explicit --operator in the primary checkout is required"
            )
        checkout = root.params["repo_root"]
        with checked():
            boundary = target(
                ctx.obj, checkout, backup, expect, receivers_stopped, confirm_cutover
            )
            emit(fn(ctx.obj, checkout, boundary, **options))

    return invoke

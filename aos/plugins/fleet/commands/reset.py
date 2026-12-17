import click

from aos.core.context import emit
from aos.core.local_config import primary
from aos.core.reset import reset as replace_fleet


@click.command()
@click.option("--apply", metavar="DIGEST", help="Approve the exact preview.")
@click.option(
    "--stopped",
    is_flag=True,
    help="Confirm all receivers, services and writers have stopped.",
)
@click.pass_context
def reset(ctx, apply, stopped):
    """Preview a fresh fleet with a private backup of state and history.

    Only the unbound operator in the primary checkout can reset. Reconcile
    external work first. This does not stop agents or change GitHub.

    \b
    Example
      aos --operator fleet reset
    """
    ws = ctx.obj
    options = ctx.find_root().params
    if (
        not ws.managed
        or ws.receiver
        or not options["operator"]
        or not ctx.meta.get("fleet_reset")
    ):
        raise click.UsageError(
            "Run aos --operator fleet reset directly from the primary checkout."
        )
    if options["repo_root"].resolve() != primary(ws.root.parent):
        raise click.UsageError(
            "Run reset from the primary checkout. It affects all linked worktrees."
        )
    if not options["dry_run"] and (bool(apply) != stopped or apply == ""):
        raise click.UsageError(
            "Preview first, then supply both --apply DIGEST and --stopped."
        )
    emit(replace_fleet(ws, None if options["dry_run"] else apply))


reset.aos_dry_run = True

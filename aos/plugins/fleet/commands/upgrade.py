import click

from aos.core.context import emit
from aos.core.upgrade import change


@click.command()
@click.option(
    "--apply", metavar="DIGEST", help="Apply exactly the previewed writer change."
)
@click.option(
    "--stopped",
    is_flag=True,
    help="Confirm every previous writer and receiver has stopped.",
)
@click.pass_obj
def upgrade(workspace, apply, stopped):
    """Check whether the enrolled writer contract needs a transition.

    Compatible builds need no pause or apply step. For a contract change
    on supported storage, pause and stop the old writers and watcher first.
    A new storage format requires a separate migration.

    Example
      aos --operator fleet upgrade
    """
    if (
        not workspace.managed
        or workspace.receiver
        or (apply is not None and not (apply and stopped))
    ):
        raise click.UsageError(
            "use --operator in a managed checkout and confirm --stopped for --apply"
        )
    cfg = workspace.root / "plugins.json"
    selected = workspace.registry(cfg.read_bytes() if cfg.exists() else None)
    emit(change(workspace.root, selected, apply))

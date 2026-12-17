import click

from aos.core.context import deliver

from ..absence import resolve_pending
from ..github import GitHub


@click.command()
@click.argument("marker")
@click.option(
    "--publisher-stopped",
    is_flag=True,
    required=True,
    help="Confirm the publisher and any in-flight request have stopped.",
)
@click.option(
    "--evidence",
    required=True,
    help="Reference to independent evidence of shutdown and the observed write.",
)
@click.pass_obj
def reconcile(workspace, marker, publisher_stopped, evidence):
    """Verify a board creation, edit, report or closure that reached GitHub.

    Example
      aos --operator board reconcile MARKER --publisher-stopped --evidence incident-42
    """
    if not workspace.managed or workspace.receiver:
        raise click.UsageError("use --operator in an enrolled repository")
    workspace.verify_repository(workspace.repository)
    with workspace.authority() as authority:
        deliver(
            resolve_pending(
                authority,
                GitHub(workspace.repository),
                marker,
                publisher_stopped=publisher_stopped,
                evidence=evidence,
                applied=True,
            )
        )

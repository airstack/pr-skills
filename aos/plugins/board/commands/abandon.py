import click

from aos.core.context import deliver

from ..absence import abandon as resolve
from ..github import GitHub


@click.command()
@click.argument("marker")
@click.option(
    "--publisher-stopped",
    is_flag=True,
    required=True,
    help="Confirm the publishing command and in-flight request have stopped.",
)
@click.option(
    "--evidence",
    required=True,
    help="Reference to independent proof the pending write never reached GitHub.",
)
@click.pass_obj
def abandon(workspace, marker, publisher_stopped, evidence):
    """Retire a verified absent write or authorize one exact close retry.

    Read board pending first. A timeout or a missing comment alone is insufficient.

    Example
      aos --operator board abandon MARKER --publisher-stopped --evidence incident-42
    """
    if not workspace.managed or workspace.receiver:
        raise click.UsageError("use --operator in an enrolled repository")
    workspace.verify_repository(workspace.repository)
    with workspace.authority() as authority:
        deliver(
            resolve(
                authority,
                GitHub(workspace.repository),
                marker,
                publisher_stopped=publisher_stopped,
                evidence=evidence,
            )
        )

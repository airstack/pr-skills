import click

from aos.core.context import deliver

from ..github import GitHub
from ..lifecycle import rotate as transition


@click.command()
@click.option(
    "--previous",
    type=click.IntRange(min=1),
    help="Current board number. Omit only for the first board.",
)
@click.option("--intent", required=True, help="Reuse the same name on retry.")
@click.option("--title", default="Fleet coordination", show_default=True)
@click.option(
    "--publish",
    is_flag=True,
    help="Authorize creating the issue and closing its predecessor.",
)
@click.pass_obj
def rotate(workspace, previous, intent, title, publish):
    """Open a board and verify it before closing the previous issue.

    Example
      aos board rotate --previous 42 --intent daily-17 --publish
    """
    if not workspace.managed or not workspace.receiver or not publish:
        raise click.UsageError(
            "a bound director, an enrolled repository and --publish are required"
        )
    workspace.verify_repository(workspace.repository)
    with workspace.authority() as authority:
        deliver(
            transition(authority, GitHub(workspace.repository), previous, intent, title)
        )

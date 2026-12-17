import click

from aos.core.context import deliver

from ..github import GitHub
from ..github import publish as send_directive


@click.command()
@click.option("--repo", required=True)
@click.option("--lane", required=True)
@click.option(
    "--intent",
    required=True,
    help="Stable directive name. Repeat unchanged to reconcile.",
)
@click.option("--body-file", type=click.File("r"), required=True)
@click.option(
    "--publish", is_flag=True, help="Authorize posting this directive to GitHub."
)
@click.pass_obj
def directive(workspace, repo, lane, intent, body_file, publish):
    """Post a director's order once. A retry checks the original destination.

    Example
      aos --as lead d1 board directive --repo example/project --lane ops --intent n42 --body-file order.md --publish
    """
    if not publish or not workspace.receiver or not intent.strip():
        raise click.UsageError("a bound director, --intent and --publish are required")
    if not workspace.managed:
        raise click.UsageError("GitHub publication requires an enrolled --repo-root")
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        deliver(
            send_directive(authority, GitHub(repo), lane, body_file.read(32001), intent)
        )

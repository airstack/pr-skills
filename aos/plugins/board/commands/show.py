import click

from aos.core.context import emit

from ..body import checked, sections
from ..github import GitHub, verify
from ..github import header as board_header


@click.command()
@click.option(
    "--repo", help="GitHub OWNER/REPOSITORY. Defaults to the enrolled repository."
)
@click.option("--plan", is_flag=True, help="Include the Plan text.")
@click.option(
    "--header",
    is_flag=True,
    help="Print the required board header without contacting GitHub.",
)
@click.pass_obj
def show(workspace, repo, header, plan):
    """Verify that the unique active board belongs to this fleet.

    Example
      aos board show --repo example/project --header
    """
    with workspace.authority() as authority:
        if header:
            emit({"header": board_header(authority.state)})
        else:
            repo = repo or workspace.repository
            if not repo:
                raise click.UsageError(
                    "--repo is required outside an enrolled repository"
                )
            workspace.verify_repository(repo)
            forge = GitHub(repo)
            issue = forge.active()
            board = verify(issue, authority.state)
            version = checked(issue, authority.state, forge.repo, board)
            _, text, beat = sections(issue["body"])
            emit(
                {
                    "board": board,
                    "version": version,
                    "heartbeat": beat,
                    **({"plan": text} if plan else {}),
                }
            )

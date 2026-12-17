import click

from aos.core.cli_fields import observed
from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..validation import validate
from ._ci import diagnostic


@click.command()
@observed
@click.option("--plan", required=True)
@click.option(
    "--approve",
    help="Run only the exact previewed commands and approve listed resolutions.",
)
@click.pass_obj
@diagnostic
def gates(workspace, pr, repo, head, issues, plan, approve):
    """Preview checks on a queued PR. Only an enrolled operator can approve them.

    Example
      aos --operator landing gates 7 --repo org/repo --head HEAD --plan ID --issue 42
    """
    if not workspace.managed or workspace.receiver:
        raise click.UsageError("use --operator in an enrolled checkout")
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        deliver(
            validate(
                authority,
                GitHub(repo),
                workspace.root.parent.parent,
                pr,
                head,
                issues,
                plan,
                approve,
            )
        )

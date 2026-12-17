import click

from aos.core.cli_fields import NUMBER
from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..github import observe


@click.command()
@click.argument("pr", type=NUMBER)
@click.option("--repo", help="Check current GitHub inputs in OWNER/REPOSITORY.")
@click.option("--head", help="Expected head for a fresh check.")
@click.option(
    "--issue",
    "issues",
    multiple=True,
    type=NUMBER,
    help="Repeat for each assigned issue.",
)
@click.pass_obj
def classification(workspace, pr, repo, head, issues):
    """Read the recorded class. Supply repo, head and issues to check freshness.

    Example
      aos pr review classification 7 --repo org/repo --head HEAD --issue 42
    """
    if bool(repo) != bool(head) or (issues and not repo):
        raise click.UsageError("Supply both --repo and --head to check freshness.")
    params = {"pr": pr}
    if repo:
        workspace.verify_repository(repo)
        params["evidence"] = observe(GitHub(repo), pr, issues, head)
    with workspace.authority(readonly=True) as authority:
        deliver(authority.provider_call("review.classification", params))

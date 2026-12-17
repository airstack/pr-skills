import click

from aos.core.cli_fields import NUMBER
from aos.core.context import deliver

from ..submission import current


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
    """Read the recorded class. Supply --head to check freshness.

    Example
      aos pr review classification 7 --repo org/repo --head HEAD --issue 42
    """
    if (repo or issues) and not head:
        raise click.UsageError("Supply --head to check freshness.")
    params = {"pr": pr}
    with workspace.authority(readonly=True) as authority:
        if head:
            params["evidence"] = current(workspace, authority, pr, head, repo, issues)
        deliver(authority.provider_call("review.classification", params))

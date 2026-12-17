import click

from aos.core.context import deliver
from aos.plugins.board.github import GitHub
from aos.plugins.rounds.github import landing_policy


@click.command()
@click.option("--limit", type=click.IntRange(1, 32), default=1, show_default=True)
@click.option(
    "--repo",
    help="Check all your queued plans against the current target policy in OWNER/REPO.",
)
@click.pass_obj
def ready(workspace, limit, repo):
    """Inspect the first eligible run or grant. Only --repo reads GitHub.

    Example
      aos pr landing ready --limit 4 --repo org/repo
    """
    params = {"limit": limit}
    if repo:
        workspace.verify_repository(repo)
        params.update(landing_policy(GitHub(repo)))
    with workspace.authority(readonly=True) as authority:
        deliver(authority.provider_call("landing.ready", params))

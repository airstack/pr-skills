import sys

import click

from ._operator import cutover


@click.command()
@click.option("--repo", required=True, help="Exact OWNER/REPO in the paused authority.")
@click.option(
    "--node", required=True, help="Expected stable GitHub repository node ID."
)
@click.option(
    "--recheck-queued",
    is_flag=True,
    help="Replace all previewed unclaimed rows with fresh review requests.",
)
@cutover
def promote(workspace, checkout, boundary, repo, node, recheck_queued):
    """Read replacement JSON from stdin, verify the GitHub node and publish paused state.

    Sealing ends rollback. An interrupted publication requires the same plan.

    Example
      aos --repo-root . --operator migration promote BACKUP --expect DIGEST --receivers-stopped --confirm-cutover --repo OWNER/REPO --node NODE < replacements.json
    """
    from ..operator import activate

    return activate(
        workspace,
        checkout,
        boundary,
        repo,
        node,
        sys.stdin.buffer,
        recheck_queued,
    )

from pathlib import Path

import click

from aos.plugins.workspace.local import Local

from ..package import package
from ._common import NUMBER, observed


@click.command()
@click.argument("pr", type=NUMBER)
@click.option("--head", required=True, help="Expected 40-character head SHA.")
@click.option("--since", help="Previous reviewed ancestor SHA for a fix round.")
@observed
def review_package(ws, forge, pr, head, since):
    """Build a complete local Git diff against the verified PR merge base.

    The commits must already be available in the enrolled repository.

    Example
      aos --repo-root . --operator pr review-package 7 --repo org/repo --head SHA
    """
    local = Local(ws)
    repo = local.primary()
    scratch = Path(local.scratch(pr=pr)["path"])
    return package(forge, repo, scratch, pr, head, since)

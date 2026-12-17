from pathlib import Path
from typing import get_args

import click

from aos.core.cli_fields import target
from aos.core.context import deliver

from ..contracts import Disposition
from ..github import package


@click.command()
@target
@click.option("--plan", required=True)
@click.option(
    "--package",
    "path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option("--verdict", required=True, type=click.Choice(get_args(Disposition)))
@click.option(
    "--finding",
    "findings",
    multiple=True,
    help="Finding reference, required for a block.",
)
@click.option(
    "--resolve-finding",
    "resolved",
    multiple=True,
    help="After re-reading a body-only fix, name every earlier blocker of your own on this plan.",
)
@click.option("--edited", is_flag=True)
@click.pass_obj
def attest(workspace, pr, head, path, **payload):
    """Record this reader's result for exactly the assigned package.

    Use the independent reviewer seat named on the plan. A reviewer sharing
    the owner's session needs a fresh receiver and plan before reading.

    Example
      aos --as r r1 review attest 7 --head HEAD --plan ID --package review.md --verdict approved
    """
    with workspace.authority() as authority:
        sha, _ = package(path, pr, head)
        deliver(
            authority.provider_call(
                "review.attest", {"pr": pr, "head": head, "package": sha, **payload}
            )
        )

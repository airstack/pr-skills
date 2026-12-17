from pathlib import Path

import click

from aos.core.cli_fields import target
from aos.core.context import deliver

from ..github import package

FILE = click.Path(exists=True, dir_okay=False, path_type=Path)


@click.command()
@target
@click.option("--classification", required=True)
@click.option("--implementer", help="Required except for review-only assignments.")
@click.option("--reader", "readers", multiple=True)
@click.option("--cold", multiple=True, help="Fresh reader for the full second pass.")
@click.option("--package", "regular", type=FILE)
@click.option("--cold-package", "full", type=FILE)
@click.option("--previous", help="Previous plan ID when replacing an earlier roster.")
@click.pass_obj
def plan(workspace, pr, head, regular, full, **payload):
    """Bind reviewer executions to the classification, head and checked packages.

    Run before the read. Give each reviewer an independent seat, identity
    and receiver. Do not share the owner or implementer session.

    Example
      aos --as o o1 review plan 7 --head HEAD --classification ID --implementer i --reader r --package review.md
    """
    with workspace.authority() as authority:
        if regular:
            payload["package"], payload["package_base"] = package(regular, pr, head)
        if full:
            payload["cold_package"], payload["cold_base"] = package(full, pr, head)
        deliver(
            authority.provider_call("review.plan", {"pr": pr, "head": head, **payload})
        )

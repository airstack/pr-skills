from typing import get_args

import click

from aos.core.context import emit
from aos.plugins.controls import Control

from ..preflight import inspect

ACTIONS = get_args(Control.__annotations__["action"])


@click.command()
@click.option(
    "--action",
    type=click.Choice(ACTIONS),
    default="all",
    show_default=True,
    help="Check general holds and any hold on this action. All checks every action.",
)
@click.option(
    "--pr",
    type=click.IntRange(1, 2**63 - 1),
    help="Include this PR and its recorded issues.",
)
@click.option("--issue", type=click.IntRange(1, 2**63 - 1), help="Include this issue.")
@click.pass_obj
def check(workspace, action, pr, issue):
    """Inspect holds and handoff freezes without granting permission to write.

    Include the current seat and lane. Without a target, check assigned work.
    Exit 1 on a hold or freeze. The protected action rechecks current evidence.

    Example
      aos --as o o1 fleet check --pr 7 --action push
    """
    with workspace.authority(readonly=True) as authority, authority.snapshot() as ctx:
        report = inspect(ctx, pr, issue, ACTIONS if action == "all" else (action,))
    emit(report)
    if not report["clear"]:
        raise click.exceptions.Exit(1)

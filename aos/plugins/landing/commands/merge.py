import click

from aos.core.api import Refused
from aos.core.cli_fields import NUMBER, observed
from aos.core.context import deliver
from aos.core.invocation import active
from aos.plugins.board.github import GitHub

from ..publication import merge as publish_merge
from ._ci import diagnostic


@click.command()
@observed
@click.option("--plan", required=True)
@click.option("--generation", type=NUMBER, required=True)
@click.option(
    "--publish",
    is_flag=True,
    help="Submit exactly one SHA-pinned merge after the checks.",
)
@click.pass_obj
@diagnostic
def merge(workspace, pr, head, repo, issues, plan, generation, publish):
    """Check the granted landing. Publication requires an enrolled merger and explicit opt-in.

    Example
      aos --as m m1 landing merge 7 --repo org/repo --head HEAD --issue 42 --plan ID --generation 1
    """
    if not workspace.managed:
        raise click.UsageError("use the enrolled checkout")
    workspace.verify_repository(repo)
    preview = active.get() and active.get().dry_run
    if preview:
        publish = False
    with workspace.authority(readonly=bool(preview)) as authority:
        deliver(
            publish_merge(
                authority, GitHub(repo), pr, head, issues, plan, generation, publish
            )
        )


merge.aos_dry_run = True


def validate(workspace, params):
    """Check the actor before any publication hooks, independent of skill reads."""
    if workspace.managed:
        with workspace.authority(readonly=True) as auth, auth.snapshot() as view:
            if view.actor.role != "merger":
                raise Refused("role_denied")


merge.aos_validate = validate

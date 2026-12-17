import click

from aos.core.cli_fields import NUMBER, target
from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..destination import inspect


@click.command()
@target
@click.option("--repo", required=True)
@click.option("--generation", type=NUMBER, required=True)
@click.pass_obj
def reconcile(workspace, pr, head, repo, generation):
    """Inspect the exact GitHub head after confirmed merger shutdown.

    Example
      aos --as d d1 landing reconcile 7 --repo org/repo --head HEAD --generation 1
    """
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        forge = GitHub(repo)
        observation = inspect(forge, pr, head)
        deliver(
            authority.provider_call(
                "landing.reconcile",
                {"pr": pr, "head": head, "generation": generation, **observation},
            )
        )

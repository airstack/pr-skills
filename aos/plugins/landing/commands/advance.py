import click

from aos.core.api import Refused
from aos.core.cli_fields import NUMBER, observed
from aos.core.context import deliver
from aos.plugins.board.github import GitHub
from aos.plugins.rounds.github import observe

from ..destination import inspect


@click.command()
@observed
@click.option("--generation", type=NUMBER, required=True)
@click.option("--next-pr", type=NUMBER, required=True)
@click.option("--next-head", required=True)
@click.option("--next-plan", required=True)
@click.pass_obj
def advance(
    workspace, pr, head, repo, issues, generation, next_pr, next_head, next_plan
):
    """Verify a merge and grant the next PR to the same merger.

    Supply every issue of the NEXT assignment with --issue.

    Example
      aos landing advance 7 --head HEAD --generation 1 --repo org/repo --next-pr 8 --next-head SHA --next-plan PLAN --issue 42
    """
    workspace.verify_repository(repo)
    with workspace.authority() as authority:
        forge = GitHub(repo)
        observed = inspect(forge, pr, head)
        if observed["outcome"] != "merged":
            raise Refused("landing.confirmation_required")
        evidence = observe(forge, next_pr, issues, next_head)
        deliver(
            authority.provider_call(
                "landing.advance",
                {
                    "pr": pr,
                    "head": head,
                    "generation": generation,
                    "merge_sha": observed["merge_sha"],
                    "target": observed["target"],
                    "repository_id": observed["repository_id"],
                    "next_pr": next_pr,
                    "next_head": next_head,
                    "next_plan": next_plan,
                    "evidence": evidence,
                },
            )
        )

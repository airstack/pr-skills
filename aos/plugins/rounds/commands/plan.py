from pathlib import Path

import click

from aos.core.api import Refused
from aos.core.context import deliver
from aos.plugins.workspace.local import git

from ..github import package
from ..publication import announce, assigned, destination, review_target

FILE = click.Path(exists=True, dir_okay=False, path_type=Path)


@click.command()
@review_target
@click.option("--classification", required=True)
@click.option("--implementer", help="Required except for review-only assignments.")
@click.option("--reader", "readers", multiple=True)
@click.option("--cold", multiple=True, help="Fresh reader for the full second pass.")
@click.option("--package", "regular", type=FILE)
@click.option("--cold-package", "full", type=FILE)
@click.option("--previous", help="Previous plan ID when replacing an earlier roster.")
@click.option("--publish", is_flag=True, help="Publish a signed round-start comment.")
@click.pass_obj
def plan(workspace, pr, head, regular, full, publish, repo, issues, **payload):
    """Bind reviewer executions to the classification, head and checked packages.

    Run before the read. Give each reviewer an independent seat, identity
    and receiver. Do not share the owner or implementer session.

    Example
      aos --as o o1 review plan 7 --head HEAD --classification ID --implementer i --reader r --package review.md --publish
    """
    forge = destination(workspace, repo) if publish else None
    if repo and not publish:
        workspace.verify_repository(repo)
    with workspace.authority() as authority:
        issues, full_base = assigned(authority, pr, issues)
        if regular:
            payload["package"], payload["package_base"] = package(regular, pr, head)
            base = payload["package_base"]
            if full_base and base != full_base:
                if (
                    base == head
                    or git(
                        Path.cwd(), "--no-replace-objects", "merge-base", base, head
                    ).strip()
                    != base.encode()
                ):
                    raise Refused("review.incomplete_package")
                payload["verified_base"] = base
        if full:
            payload["cold_package"], payload["cold_base"] = package(full, pr, head)
        result = authority.provider_call(
            "review.plan", {"pr": pr, "head": head, **payload}
        )
        if result.exit_code or not publish:
            return deliver(result)
        announce(authority, forge, result, head, issues, start=True)

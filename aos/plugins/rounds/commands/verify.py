import click

from aos.plugins.rounds.publication import aggregate, review_target
from aos.plugins.rounds.submission import submit


@click.command()
@review_target
@click.option("--plan", required=True)
@click.option("--publish", is_flag=True, help="Publish the signed aggregate verdict.")
@click.pass_obj
def verify(workspace, publish, **options):
    """Compare the approved plan against a fresh GitHub observation.

    Example
      aos --as o o1 review verify 7 --repo org/repo --head HEAD --issue 42 --plan ID
    """
    if publish:
        return aggregate(workspace, "review.verify", **options)
    submit(workspace, "review.verify", **options)

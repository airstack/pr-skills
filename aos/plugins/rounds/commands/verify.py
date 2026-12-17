import click

from aos.core.cli_fields import observed
from aos.plugins.rounds.submission import submit


@click.command()
@observed
@click.option("--plan", required=True)
@click.pass_obj
def verify(workspace, **options):
    """Compare the approved plan against a fresh GitHub observation.

    Example
      aos --as o o1 review verify 7 --repo org/repo --head HEAD --issue 42 --plan ID
    """
    submit(workspace, "review.verify", **options)

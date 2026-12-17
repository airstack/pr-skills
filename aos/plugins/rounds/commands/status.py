import click

from aos.core.cli_fields import NUMBER
from aos.plugins.rounds.publication import aggregate, review_target
from aos.plugins.rounds.submission import submit


@click.command()
@review_target
@click.option("--plan", required=True)
@click.option("--publish", is_flag=True, help="Publish the signed aggregate verdict.")
@click.option(
    "--round-start", is_flag=True, help="Recover a round-start with --publish."
)
@click.option(
    "--finding",
    "ids",
    multiple=True,
    type=NUMBER,
    help="Public blocking finding comment ID. Repeat for multiple findings.",
)
@click.pass_obj
def status(workspace, publish, round_start, ids, **options):
    """Inspect a review against the current head and assigned issues.

    Example
      aos review status 7 --repo org/repo --head HEAD --issue 42 --plan ID
    """
    if publish:
        return aggregate(
            workspace, "review.status", start=round_start, ids=ids, **options
        )
    if round_start or ids:
        raise click.UsageError("--round-start and --finding require --publish.")
    submit(workspace, "review.status", **options)

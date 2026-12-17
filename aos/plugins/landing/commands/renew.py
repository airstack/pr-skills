import click

from aos.core.cli_fields import NUMBER, observed
from aos.plugins.rounds.submission import submit


@click.command()
@observed
@click.option("--plan", required=True, help="Approved plan ID for the granted head.")
@click.option(
    "--generation", type=NUMBER, required=True, help="Current grant generation."
)
@click.option(
    "--after-renewal",
    type=click.IntRange(0, 2**63 - 2),
    required=True,
    help="Renewals from landing status, initially zero. Retry with the same value.",
)
@click.pass_obj
def renew(workspace, **options):
    """Refresh an unattempted grant for the same live merger, after fresh review checks.

    Example
      aos --as m m1 landing renew 7 --repo org/repo --head HEAD --issue 42 --plan ID --generation 1 --after-renewal 0
    """
    submit(workspace, "landing.renew", **options)

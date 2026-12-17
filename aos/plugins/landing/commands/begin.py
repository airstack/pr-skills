import click

from aos.core.cli_fields import NUMBER, observed
from aos.plugins.rounds.submission import submit


@click.command()
@observed
@click.option("--plan", required=True)
@click.option("--generation", type=NUMBER, required=True)
@click.pass_obj
def begin(workspace, **options):
    """Check live review evidence and record a merge intent. No merge is issued.

    Example
      aos --as m m1 landing begin 7 --repo org/repo --head HEAD --issue 42 --plan ID --generation 1
    """
    submit(workspace, "landing.begin", **options)

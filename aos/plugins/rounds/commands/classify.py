import click

from aos.core.cli_fields import observed
from aos.plugins.rounds.submission import submit

from ..evidence import LEVELS


@click.command()
@observed
@click.option("--owner", required=True)
@click.option("--level", type=click.Choice(LEVELS), required=True)
@click.option("--reads", type=click.IntRange(0, 64), required=True)
@click.option("--cold", type=click.IntRange(0, 64), required=True)
@click.option("--previous", help="Previous classification ID when replacing a ruling.")
@click.option(
    "--carry-plan",
    help="Preserve this verified signoff for an equivalent prose change only. Requires --previous and --reviewed-policy.",
)
@click.option(
    "--reviewed-policy",
    help="Observed policy digest from review classification after reviewing the text change.",
)
@click.pass_obj
def classify(workspace, **options):
    """Read the current GitHub inputs and record the root's minimum review depth.

    Example
      aos --as d d1 review classify 7 --repo org/repo --head HEAD --issue 42 --owner o --level standard --reads 1 --cold 0
    """
    submit(workspace, "review.classify", **options)

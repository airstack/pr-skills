import click

from aos.core.cli_fields import NUMBER, target
from aos.plugins.rounds.submission import submit

from ..evidence import LEVELS


@click.command()
@target
@click.option("--repo", help="Defaults to the enrolled repository.")
@click.option(
    "--issue",
    "issues",
    multiple=True,
    type=NUMBER,
    help="Defaults to the assigned issues.",
)
@click.option("--owner")
@click.option("--level", type=click.Choice(LEVELS))
@click.option("--reads", type=click.IntRange(0, 64))
@click.option("--cold", type=click.IntRange(0, 64))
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
    """Derive ordinary review depth for the assigned owner.

    Roots specify --owner, --level, --reads and --cold for explicit rulings.

    Example
      aos --as o o1 pr review classify 7 --head HEAD
      aos --as d d1 review classify 7 --repo org/repo --head HEAD --issue 42 --owner o --level standard --reads 1 --cold 0
    """
    options["owner"] = options["owner"] or workspace.caller.seat
    submit(workspace, "review.classify", **options)

import click

from ._common import efforts, policy_options, submit


@click.command()
@policy_options
@click.option(
    "--pr",
    type=click.IntRange(1),
    help="Keep the choice for later vendor comparisons on this PR.",
)
@click.option(
    "--effort",
    type=efforts,
    help="Lower effort or raise it by one step for this dispatch.",
)
@click.option("--reason", help="Justification for a one-time change.")
@click.pass_obj
def pick(workspace, **params):
    """Select an available route for each required model. Gaps exit 1.

    Use owner for review-owner and reviewer for review-reader. A one-time
    effort change needs a reason and no lane or scope, even for a director.
    Persistent changes require operator approval.

    Example
      aos fleet models pick reviewer --pr 7
      aos fleet models pick ruler --effort low --reason "One short ruling"
      aos fleet models pick merger
    """
    submit(workspace, "pick", **params)

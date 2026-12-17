import click

from ._common import approval_options, efforts, policy_options, submit


@click.command()
@policy_options
@approval_options
@click.option("--model", help="Available canonical model ID.")
@click.option("--effort", type=efforts)
@click.option(
    "--replace", help="Required for a model substitution in an all-reader panel."
)
@click.option(
    "--lane",
    help="Restrict this override to callers in one lane. Default is fleet-wide.",
)
@click.pass_obj
def approve(workspace, **params):
    """Apply a time-limited operator override tied to this role's policy.

    Example
      aos --operator fleet models approve designer --lane deploy --effort high --minutes 30 --reason "Owner requested a longer design pass"
    """
    submit(workspace, "approve", **params)

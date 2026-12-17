import click

from ._common import approval_options, submit


@click.command()
@click.argument("instance")
@click.option("--model", help="Exclude just one model on the named instance.")
@approval_options
@click.pass_obj
def avoid(workspace, **params):
    """Exclude this instance from new picks for a bounded period. Operator only.

    Example
      aos models avoid claudeAgent --minutes 120 --reason "Owner requested quota pause"
    """
    submit(workspace, "avoid", **params)

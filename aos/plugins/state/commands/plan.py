import click

from aos.core.context import argument, deliver


@click.command()
@click.argument("operation")
@click.argument("payload")
@click.pass_obj
def plan(workspace, operation, payload):
    """Preview a declared repair without committing any domain changes.

    Save the entire JSON result. Apply checks the plan and resource revisions.

    \b
    Example
      aos state plan control.release '{"token":"maintenance"}' > plan.json
    """
    with workspace.authority() as authority:
        deliver(authority.plan(operation, argument(payload)))

import click


@click.command()
@click.pass_obj
def status(workspace):
    """Count pending deliveries by scope type.

    An empty pending object means no deliveries remain in this workspace.

    \b
    Example
      aos --workspace trial status
    """
    with workspace.session():
        pass

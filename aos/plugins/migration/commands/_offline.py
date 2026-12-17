import click


def check(workspace):
    if workspace.managed or workspace.receiver:
        raise click.UsageError("use a new offline workspace as the local operator")

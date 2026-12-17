import click

from ..store import local, match


@click.command()
@click.option("--execution", help="Exact execution. Takes precedence over both IDs.")
@click.option("--session", help="Native session ID.")
@click.option("--thread", help="T3 thread ID.")
@click.pass_obj
def has(workspace, execution, session, thread):
    """Find a finished session report. With no selector, use this execution.

    Example
      aos reports has --execution d1
    """
    if not (execution or session or thread):
        if not workspace.receiver:
            raise click.UsageError("give an execution, session or thread")
        execution = workspace.receiver.execution
    unfinished = []
    for row in reversed(local(workspace).load()):
        if match(row.fields, execution, session, thread):
            errors = row.problems()
            if not errors:
                click.echo(row.path)
                return
            unfinished.append(f"UNFINISHED|{row.path}|" + ", ".join(errors))
    for line in unfinished:
        click.echo(line)
    raise click.exceptions.Exit(1)

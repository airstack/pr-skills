import click

from aos.core.context import emit

from ...inspection import capabilities


@click.command()
@click.pass_context
def inspect(ctx):
    """Show harness markers, installed operations and local enrollment checks.

    Prints no session IDs, machine identifiers or paths. Does not probe providers.

    Example
      aos --repo-root . --operator runtime inspect
    """
    emit(capabilities(ctx.obj, ctx.find_root().params.get("repo_root")))

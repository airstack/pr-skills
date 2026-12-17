import click

from aos.core.context import emit
from aos.core.extensions import activate as approve
from aos.core.invocation.mount import bundled


@click.command()
@click.argument("digest")
@click.pass_context
def activate(ctx, digest):
    """Activate exactly the reviewed plugin selection for this repository.

    Example
      aos --repo-root . --operator setup activate DIGEST
    """
    root = ctx.find_root()
    if not root.params["repo_root"] or not root.params["operator"]:
        raise click.UsageError("use --repo-root PATH --operator")
    emit(
        approve(
            root.params["repo_root"],
            bundled(root.command.commands),
            digest,
            operator=True,
        )
    )

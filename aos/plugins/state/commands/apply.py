import click

from aos.core.context import argument, deliver


@click.command()
@click.argument("file", type=click.File("r"))
@click.pass_obj
def apply(workspace, file):
    """Recheck and commit one previously previewed repair.

    Use the same workspace and actor. If revisions conflict, preview again.

    \b
    Example
      aos state apply plan.json
    """
    preview = argument(file.read(65537))
    if not isinstance(preview, dict) or preview.get("code") != "preview":
        raise click.BadParameter("expected state plan output")
    with workspace.authority() as authority:
        deliver(authority.apply(preview.get("data")))

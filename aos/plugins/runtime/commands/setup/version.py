import click

from aos.core.context import emit
from aos.core.registry import WRITER_CONTRACT


@click.command()
@click.pass_context
def version(ctx):
    """Show the running build and installed component digests without fleet access.

    Example
      aos --operator setup version
    """
    from aos.distribution.release import release

    repo = ctx.find_root().params.get("repo_root")
    result = {"writer": ctx.obj.registry(None).writer, "contract": WRITER_CONTRACT}
    if repo:
        result["installed"] = release(repo).summary
    emit(result)


version.aos_write = False

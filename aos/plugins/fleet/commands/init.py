import click

from aos.core.context import emit
from aos.core.enrollment import initialize


@click.command()
@click.option("--repo", required=True, help="GitHub OWNER/REPOSITORY to verify.")
@click.pass_obj
def init(workspace, repo):
    """Enroll an empty Git checkout after verifying GitHub repository identity.

    Example
      aos --repo-root . --operator fleet init --repo example/project
    """
    if workspace.receiver or not workspace.managed:
        raise click.UsageError("use --repo-root PATH --operator")
    node = workspace.lookup(repo)
    emit(
        initialize(
            workspace.root, repo, node, workspace.registry(None), workspace.decode
        )
    )

import click

from aos.core.context import deliver

from ..github import GitHub
from ..github import publish as submit


@click.command()
@click.option("--lane", required=True)
@click.option("--intent", required=True)
@click.option("--body-file", type=click.File("r"), required=True)
@click.option("--publish", is_flag=True)
@click.pass_obj
def report(workspace, lane, intent, body_file, publish):
    """Post a lane report and wake its supervising director.

    Example
      aos board report --lane deploy --intent r15 --body-file report.md --publish
    """
    if (
        not workspace.managed
        or not workspace.receiver
        or not publish
        or not intent.strip()
    ):
        raise click.UsageError(
            "a bound coordinator, --intent and --publish are required"
        )
    workspace.verify_repository(workspace.repository)
    with workspace.authority() as authority:
        deliver(
            submit(
                authority,
                GitHub(workspace.repository),
                lane,
                body_file.read(32001),
                intent,
                report=True,
            )
        )

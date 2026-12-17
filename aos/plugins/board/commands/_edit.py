import click

from aos.core.context import deliver

from ..github import GitHub
from ..maintenance import maintain


def options(*, heartbeat=False):
    def decorate(fn):
        fn = click.option(
            "--publish", is_flag=True, help="Authorize this public GitHub operation."
        )(fn)
        fn = click.option(
            "--expect", required=not heartbeat, help="Version printed by board show."
        )(fn)
        fn = click.option(
            "--intent", required=True, help="Reuse exactly this name on retry."
        )(fn)
        return click.argument("board", type=click.IntRange(1, 2**63 - 1))(fn)

    return decorate


def run(workspace, action, board, intent, expect, publish, file=None):
    if not workspace.managed or not workspace.receiver or not publish:
        raise click.UsageError(
            "a bound director, enrolled repository and --publish are required"
        )
    content = None
    if file is not None:
        content = file.read(32001)
        if len(content) > 32000:
            raise click.UsageError("file too large")
    workspace.verify_repository(workspace.repository)
    with workspace.authority() as authority:
        deliver(
            maintain(
                authority,
                GitHub(workspace.repository),
                board,
                action,
                intent,
                expect,
                content,
            )
        )

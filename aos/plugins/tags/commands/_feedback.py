import click

from aos.core.cli_fields import NUMBER, target
from aos.core.context import deliver
from aos.plugins.board.github import GitHub

from ..publication import publish


def feedback(action, summary, example, *options):
    @target
    @click.option("--repo", required=True, help="Enrolled GitHub OWNER/REPOSITORY.")
    @click.option(
        "--intent",
        required=True,
        help="Stable per-seat ID for this publication and its retries.",
    )
    @click.option(
        "--body-file",
        required=True,
        type=click.File("rb"),
        help="UTF-8 feedback file or - for stdin.",
    )
    @click.option(
        "--publish", is_flag=True, required=True, help="Authorize one public comment."
    )
    @click.pass_obj
    def submit(workspace, repo, body_file, **params):
        if not params.pop("publish") or not workspace.managed or not workspace.receiver:
            raise click.UsageError("Enrolled seat and --publish required.")
        try:
            body = body_file.read(16001)
            if len(body) > 16000:
                raise click.UsageError("Use at most 16000 UTF-8 bytes.")
            text = body.decode()
        except UnicodeDecodeError as exc:
            raise click.UsageError("Expected UTF-8.") from exc
        workspace.verify_repository(repo)
        with workspace.authority() as authority:
            deliver(publish(authority, GitHub(repo), action, body=text, **params))

    for option in reversed(options):
        submit = option(submit)
    return click.command(
        action,
        help=f"{summary}\n\n\\b\nExample\n  aos --repo-root . --as {example} --repo org/repo --head HEAD --intent note7 --body-file - --publish",
    )(submit)


def finding_ids(required):
    return click.option(
        "--finding",
        "ids",
        type=NUMBER,
        multiple=True,
        required=required,
        help="Verified finding comment ID. Repeat for several IDs.",
    )

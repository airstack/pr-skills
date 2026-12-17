import os
from time import time_ns
from uuid import uuid4

import click

from aos.core.context import emit
from aos.core.local_config import diagnostics
from aos.core.tracing import record


@click.command()
@click.option("--title", required=True, help="Short public issue title.")
@click.option(
    "--body-file",
    required=True,
    type=click.File("rb"),
    help="Public Markdown, or - for stdin. Exclude private data.",
)
@click.option(
    "--kind",
    type=click.Choice(["bug", "enhancement"]),
    default="bug",
    show_default=True,
)
@click.option(
    "--publish",
    is_flag=True,
    help="File one issue on GitHub after reviewing the preview.",
)
@click.pass_context
def report(ctx, title, body_file, kind, publish):
    """Preview an upstream pr-skills issue with version and public attribution.

    Include the steps, expected behavior and actual result. Check the destination,
    signature and possible duplicates before adding --publish. Only publish
    with permission. Use --dry-run to skip GitHub entirely.

    Example
      aos setup report --title "Watch missed a wake" --body-file issue.md
    """
    from aos.plugins.board.github import GitHub

    from ... import reporting

    opts = ctx.find_root().params
    workspace = ctx.obj
    start = time_ns()
    try:
        raw = body_file.read(65537)
        if len(raw) > 65536:
            raise click.BadParameter(
                "maximum input size is 64 KiB", param_hint="--body-file"
            )
        body = raw.decode()
    except UnicodeError as e:
        raise click.BadParameter(
            "expected UTF-8 Markdown", param_hint="--body-file"
        ) from e
    data = reporting.draft(workspace, opts["repo_root"], title, body, kind)
    if not data["destination"]:
        emit(
            {
                **data,
                "next": "No GitHub upstream configured. File this report manually.",
            }
        )
        if publish and not opts["dry_run"]:
            ctx.exit(1)
        return
    forge = GitHub(data["destination"])
    if opts["dry_run"] or not publish:
        if not opts["dry_run"]:
            try:
                data["possible_duplicates"] = reporting.similar(forge, data["title"])
            except (OSError, KeyError, ValueError, TypeError, AttributeError):
                data["warning"] = (
                    "Could not check recent issues. Check the tracker manually."
                )
        emit(
            {
                **data,
                "next": "Preview only. Review for private information before using --publish.",
            }
        )
        return
    try:
        result = reporting.publish(forge, data)
    except OSError:
        emit(
            {
                "code": "report.unknown",
                "outcome": "unknown",
                "retry": "after-reconcile",
                "next": f"Check https://github.com/{forge.repo}/issues before retrying. The issue may already exist.",
            }
        )
        ctx.exit(2)
    if workspace.history or (
        "AOS_HISTORY" not in os.environ and diagnostics(workspace.root)
    ):
        record(
            workspace,
            str(uuid4()),
            "setup.report",
            start // 1000000,
            0,
            (time_ns() - start) // 1000,
            scope=f"upstream/{forge.repo}/issues/{result['issue']}",
        )
    emit(result)


report.aos_dry_run = True

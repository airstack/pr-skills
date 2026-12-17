from pathlib import Path

import click

from aos.core.context import emit


def candidate(fn):
    return click.option(
        "--from",
        "source",
        type=click.Path(
            path_type=Path, exists=True, file_okay=False, resolve_path=True
        ),
        help="Reviewed local package directory, containing .aos-pr-skills.",
    )(
        click.option(
            "--apply",
            metavar="DIGEST",
            help="Select exactly the previewed pair. Otherwise inspect only.",
        )(fn)
    )


def run(ctx, action, source, apply):
    from aos.distribution.publication import install

    args = ctx.find_root().params
    if not args.get("repo_root") or not args.get("operator"):
        raise click.UsageError("use --repo-root PATH --operator")
    if (source is None) != (action == "rollback"):
        raise click.UsageError("choose one --from DIRECTORY or --rollback")
    emit(
        install(
            args["repo_root"],
            ctx.obj.root.parent,
            source,
            action,
            None if args["dry_run"] else apply,
        )
    )

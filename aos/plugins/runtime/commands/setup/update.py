import click

from ._install import candidate, run


@click.command()
@candidate
@click.option(
    "--rollback",
    is_flag=True,
    help="Restore the previous verified files, leaving fleet state untouched.",
)
@click.pass_context
def update(ctx, source, apply, rollback):
    """Preview or select a prepared release without requiring a fleet pause.

    Re-run with --apply DIGEST after reviewing the changelog and migration guide.
    Use --rollback to inspect the previous release, including after an interruption.

    Example
      aos --operator setup update --from /tmp/release
    """
    run(ctx, "rollback" if rollback else "update", source, apply)


update.aos_dry_run = True

import click

from ._install import candidate, run


@click.command()
@candidate
@click.pass_context
def init(ctx, source, apply):
    """Preview or install a local distribution into the primary checkout.

    This never creates a fleet, contacts a forge or fetches dependencies.

    Example
      aos --repo-root . --operator setup init --from /tmp/release
    """
    run(ctx, "init", source, apply)


init.aos_dry_run = True

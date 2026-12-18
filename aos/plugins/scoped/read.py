from pathlib import Path

import click

from ..runtime.reader import render
from .runtime import action


@action("read", write=False)
@click.argument("specs", nargs=-1, required=True, metavar="SPEC...")
@click.option(
    "-C",
    "context",
    type=click.IntRange(0, 1000),
    default=3,
    show_default=True,
    help="Context lines around each match.",
)
@click.option(
    "--max-chars", type=click.IntRange(200, 250000), default=25000, show_default=True
)
@click.pass_context
def read(ctx, specs, context, max_chars):
    """Read checkout text as PATH, PATH:N-M, PATH:N- or PATH:/regex/.

    Paths start at the checkout root, or the current directory when offline.
    Read up to 2 MiB per file. Follow the next range after a truncation.

    Example
      aos read README.md:1-25 'docs/runtime.md:/compact/'
    """
    if len(specs) > 64 or any(not s.isprintable() or len(s) > 1024 for s in specs):
        raise click.UsageError(
            "Use up to 64 printable specs of at most 1024 characters each."
        )
    root = (
        ctx.obj.root
        if ctx.meta.get("scoped")
        else ctx.find_root().params.get("repo_root") or Path.cwd()
    )
    output, failed = render(root.resolve(), specs, context, max_chars)
    click.echo(output)
    if failed:
        raise click.exceptions.Exit(1)

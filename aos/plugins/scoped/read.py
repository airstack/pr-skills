import re
from pathlib import Path

import click
import msgspec

from aos.observe import trace

from ..runtime.reader import MAX_SPEC, MAX_SPECS, render
from ..runtime.reader import read as collect
from .runtime import action


def cursor(ctx, param, value):
    if value is None:
        return None
    found = re.fullmatch(r"([1-9]\d{0,2}):([1-9]\d{0,9})", value)
    if not found:
        raise click.BadParameter("use INDEX:LINE with both numbers starting at 1")
    return int(found[1]), int(found[2])


@action("read", write=False, existing_store=True)
@click.argument("specs", nargs=-1, required=True, metavar="SELECTOR...")
@click.option(
    "-C",
    "context",
    type=click.IntRange(0, 1000),
    default=3,
    show_default=True,
    help="Context lines around each regex match.",
)
@click.option(
    "--max-chars", type=click.IntRange(200, 250000), default=25000, show_default=True
)
@click.option("--toc", is_flag=True, help="List Markdown headings and fragments.")
@click.option(
    "--resume",
    metavar="INDEX:LINE",
    callback=cursor,
    help="Continue a truncated read with the same arguments.",
)
@click.pass_context
def read(ctx, specs, context, max_chars, toc, resume):
    """Read checkout text as PATH, PATH:N-M, PATH:N-, PATH:/regex/ or PATH#heading.

    Paths start at the checkout root, or the current directory when offline.
    Quote each selector as one argument. Output shows a header and line numbers.
    Read up to 2 MiB per file. Follow the printed next selector or --resume
    after a truncation.

    Example
      aos read docs/review.md#corrections policy.md:12-35 'docs/runtime.md:/compact/'
      aos read --toc docs/review.md
    """
    if len(specs) > MAX_SPECS or any(len(s) > MAX_SPEC for s in specs):
        raise click.UsageError(
            "Use up to 64 selectors of at most 1024 characters each."
        )
    if resume and resume[0] > len(specs):
        raise click.UsageError("--resume names a selector after the last argument.")
    top = ctx.find_root()
    root = (
        ctx.obj.root
        if ctx.meta.get("scoped")
        else top.params.get("repo_root") or Path.cwd()
    )
    data, failed, facts = collect(
        root.resolve(), specs, context, max_chars, toc, resume
    )
    record(facts)
    if top.params.get("json_output"):
        click.echo(msgspec.json.encode(data).decode())
    else:
        click.echo(render(data, max_chars))
    if failed:
        raise click.exceptions.Exit(1)


def record(facts):
    """Describe each selector without text or search patterns. Never fail the read."""
    try:
        for fact in facts:
            attrs = {"selection": fact["selection"]}
            if "rel" in fact:
                attrs["file"] = trace.file_key(fact["rel"])
                attrs["revision"] = fact.get("revision")
                attrs["bytes"] = fact.get("bytes")
                attrs["lines"] = fact.get("lines")
            attrs.update(
                emitted=fact.get("emitted"),
                emitted_bytes=fact.get("emitted_bytes"),
                omitted=fact.get("omitted"),
                ranges=fact.get("ranges"),
                truncated=bool(fact.get("truncated")),
                code=fact.get("error"),
            )
            name = "read.outline" if fact["selection"] == "outline" else "read.excerpt"
            trace.event(
                name,
                severity="warn" if fact.get("error") else "info",
                **{k: v for k, v in attrs.items() if v is not None},
            )
    except (KeyError, TypeError, ValueError):
        return

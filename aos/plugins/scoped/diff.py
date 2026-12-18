"""Read pinned objects from the checkout. Never substitute a live PR for lost history."""

import os
import re
import subprocess

import click

from .context import forge
from .runtime import action, checkout

SHA = re.compile("[0-9a-f]{40}(?:[0-9a-f]{24})?")
PUBLIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")


def git(*args):
    try:
        return subprocess.check_output(
            ["git", "--no-replace-objects", *args],
            cwd=checkout(),
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            stderr=subprocess.DEVNULL,
            timeout=15,
        ).decode(errors="replace")
    except (subprocess.SubprocessError, OSError):
        return None


def attribution(trailers):
    # Git's trailer parser isolates the last block and preserves repeated keys.
    fields = {}
    for line in trailers.splitlines():
        key, _, value = line.partition(":")
        if key.lower() in ("aos-agent", "aos-skill"):
            fields.setdefault(key.lower(), set()).add(value.strip())
    if len(fields) == 2 and all(
        len(v) == 1 and PUBLIC.fullmatch(next(iter(v))) for v in fields.values()
    ):
        return next(iter(fields["aos-agent"]))
    return None


def commits(base, head):
    if not (SHA.fullmatch(base) and SHA.fullmatch(head)):
        return None
    data = git(
        "log",
        "--reverse",
        "-z",
        "--format=%H%x00%s%x00%(trailers:only)",
        f"{base}..{head}",
        "--",
    )
    if data is None:
        return None
    rows = iter(data.split("\0"))
    return [
        {"commit": sha, "subject": subject, "agent": attribution(trailers)}
        for sha, subject, trailers in zip(rows, rows, rows)
    ]


def delta(base, head, *, initial=False):
    if not (SHA.fullmatch(base) and SHA.fullmatch(head)):
        return None
    if not initial and git("merge-base", "--is-ancestor", base, head) is None:
        return None
    return git(
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        base + ("..." if initial else "..") + head,
        "--",
    )


@action("pr.diff", write=False)
@click.argument("number", type=click.IntRange(min=1))
@click.option(
    "--round",
    "revision",
    type=click.IntRange(min=1),
    help="Show the submitted delta for a review round.",
)
@click.option(
    "--reviewer-changes", is_flag=True, help="Show only attributed correction commits."
)
def diff(number, revision, reviewer_changes):
    """Inspect a PR or a published revision."""
    from .review_history import review_summary

    if reviewer_changes and revision:
        raise click.UsageError("Choose --round or --reviewer-changes")
    api = forge()
    pr = api.pull(number)
    if not revision and not reviewer_changes:
        return {"pr": number, "head": pr.head, "base": pr.base, "diff": api.diff(pr)}
    comments = api.comments(number)
    history = review_summary(api, pr, comments.items)
    if reviewer_changes:
        result = []
        complete = comments.complete and history["complete"]
        for row in history["corrections"]:
            patch = git("show", "--no-ext-diff", "--no-textconv", row["commit"], "--")
            complete = complete and patch is not None
            result.append(
                {
                    **row,
                    "patch": patch
                    if patch is not None
                    else "Missing historical object",
                }
            )
        return {
            "pr": number,
            "corrections": result,
            "complete": complete,
        }
    rounds = history["rounds"]
    if not comments.complete or revision > len(rounds):
        raise click.ClickException(
            f"Round unavailable. Inspect aos pr reviews {number}"
        )
    row = rounds[revision - 1]
    patch = delta(row["base"], row["head"], initial=revision == 1)
    if patch is None:
        raise click.ClickException(
            f"Missing historical objects or rewritten history for {row['base']}..{row['head']}. Inspect aos pr reviews {number}"
        )
    return {"pr": number, **row, "diff": patch}

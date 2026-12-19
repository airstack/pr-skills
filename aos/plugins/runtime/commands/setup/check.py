import click

from aos.core import layout
from aos.core.context import emit

from ...inspection import readiness


def retired_hooks(repo):
    """Report obsolete project hooks without showing config contents."""
    for name in (
        "t3.json",
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".codex/hooks.json",
        ".codex/config.toml",
    ):
        try:
            text = (repo / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            yield f"Could not inspect {name} for retired hooks."
            continue
        for script in ("aos-seat-hook.py", "prepare-worktree.sh"):
            if script in text:
                yield f"Check {name} for retired {script} calls. Remove obsolete hooks before resuming."


@click.command()
@click.option(
    "--role",
    "roles",
    multiple=True,
    help="Check this role. Repeat for several. Defaults to every role.",
)
@click.option(
    "--harness",
    type=click.Choice(["claude", "codex"]),
    help="Check a native inventory instead of T3 instances.",
)
@click.pass_context
def check(ctx, roles, harness):
    """Check file-based readiness. Exit 1 for installation or route gaps.

    An old or undated inventory is advisory. This command never contacts a provider.

    Example
      aos setup check --role implementer --harness codex
    """
    report = readiness(ctx.obj, ctx.find_root().params.get("repo_root"), roles, harness)
    repo = ctx.find_root().params.get("repo_root")
    if repo and (repo / layout.directory(repo) / "config/config.jsonc").exists():
        from aos.core.extensions import check as candidate
        from aos.core.invocation.mount import bundled

        report["extensions"] = candidate(
            repo, bundled(ctx.find_root().command.commands)
        )
    if repo:
        from aos.distribution.discovery import inspect

        report["claude_skills"] = inspect(repo.resolve())
        warnings = list(retired_hooks(repo))
        if warnings:
            report["hook_warnings"] = warnings
    emit(report)
    if not report["ready"]:
        raise click.exceptions.Exit(1)

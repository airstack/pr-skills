"""Installed work commands run independently of managed workspace admission."""

import os
import sqlite3
import subprocess
from pathlib import Path

WORK = {
    "config": "Inspect effective settings and validate candidate configuration.",
    "events": "Inspect local traces and coverage.",
    "read": "Read numbered files, line ranges and search matches.",
    "protocol": "Read the instructions for a role.",
    "pr": "Create, inspect, review and merge pull requests.",
    "issue": "Inspect, triage and claim issues.",
    "report": "Summarize work that needs attention.",
    "watch": "Wait for changes in your scope.",
    "board": "Inspect and coordinate shared work.",
    "message": "Exchange messages.",
    "test-broker": "Publish test evidence.",
}


def scoped_request(args):
    """Classify only the root. Leave option validation to the selected CLI."""
    tokens = iter(args)
    for token in tokens:
        if token in ("-h", "--help", "--help-all"):
            return True
        if token == "--":
            return next(tokens, None) in WORK
        if token in ("--repo", "--account"):
            next(tokens, None)
        elif not token.startswith("-"):
            return token in WORK
    return True


def describe(work):
    """Show installed actions and point to the separate operator catalog."""
    import click

    from .catalog import ADVANCED, ROOTS, help_all

    def managed_only(ctx, param, value):
        if value:
            raise click.UsageError(
                "Scoped commands do not use --operator or --raw-json. "
                "Remove --operator and use --json for structured output. "
                "For administration, see aos --operator setup --help.",
                ctx,
            )

    # Recognize these flags for diagnostics only. The normalizer preserves
    # forwarded arguments after -- and handles flags on either side of a route.
    for flag in ("--operator", "--raw-json"):
        work.params.append(
            click.Option(
                [flag],
                hidden=True,
                is_flag=True,
                expose_value=False,
                callback=managed_only,
            )
        )
    work.help = "Work from this checkout without fleet enrollment. Omit --operator. Use --json for structured output."
    work.epilog = """\b
Native commands
  aos git ARGS...    Pass arguments directly to git.
  aos gh ARGS...     Pass arguments directly to gh.

\b
Setup and administration
  aos setup --help
  aos --operator setup doctor
  aos fleet status"""

    def show_all(ctx, param, value):
        if value and not ctx.resilient_parsing:
            for title, commands in (
                ("Administration", ROOTS),
                ("API, harness and offline", ADVANCED),
            ):
                work.epilog += f"\n\n\b\n{title}"
                for name, summary in commands.items():
                    if name not in WORK:
                        work.epilog += f"\n  {name:<12} {summary}"
        help_all(ctx, param, value)

    work.params.append(
        click.Option(
            ["--help-all"],
            is_flag=True,
            is_eager=True,
            expose_value=False,
            callback=show_all,
            help="Include administration, API and harness commands.",
        )
    )
    for name, command in work.commands.items():
        if name == "policy":
            command.hidden = True
        elif name in WORK:
            command.short_help = WORK[name]


def run_scoped(checkout, args):
    import click

    from .core.api import Refused
    from .forge import ForgeError
    from .plugins.scoped.commands import cli

    if os.getenv("AOS_SEAT") or os.getenv("AOS_EXECUTION"):
        click.echo(
            "Scoped work ignores AOS_SEAT and AOS_EXECUTION. Unset them to silence this notice.",
            err=True,
        )
    try:
        work = cli(Path(checkout))
        describe(work)
        work(args=args, prog_name="aos")
    except (Refused, ForgeError) as exc:
        raise SystemExit(str(exc)) from None
    except subprocess.TimeoutExpired:
        raise SystemExit("aos: command timed out") from None
    except (OSError, ValueError, sqlite3.Error) as exc:
        click.echo(f"aos: {exc}", err=True)
        raise SystemExit(2) from None

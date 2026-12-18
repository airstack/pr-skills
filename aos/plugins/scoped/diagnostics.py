"""Inspect retained local evidence even when enrollment is unavailable."""

import sqlite3

import click

from aos.observe import inspection

from .runtime import action, checkout


@action("events.status", write=False)
def status():
    """Show local trace coverage and storage location."""
    from aos.plugins.telemetry.feeds import read_store

    directory = inspection.location(checkout())
    report = inspection.status(checkout())
    report["state_path"] = str(directory / "state.sqlite")
    try:
        report["state"] = read_store(directory, "state", None)
    except (KeyError, OSError, ValueError, sqlite3.Error):
        report["state"] = {"coverage": "unavailable"}
    return report


@action("events.trace", write=False)
@click.argument("alias")
@click.option("--logs", is_flag=True, help="Include retained private diagnostics.")
def detail(alias, logs):
    """Inspect the timing and events behind an eight-character trace alias."""
    try:
        return inspection.detail(checkout(), alias, logs)
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        raise click.ClickException(
            f"Trace unavailable ({exc}). Run aos events status."
        ) from None


def session_tools():
    from aos.plugins.distribution import run
    from aos.plugins.distribution.commands import SESSION_TOOLS

    def build(stem):
        @action("events.session." + stem.replace("_", "-"), write=False)
        @click.argument("args", nargs=-1, type=click.UNPROCESSED)
        @click.pass_context
        def tool(ctx, args):
            """Analyze private session data. Use -- --help for tool options."""
            ctx.exit(run(stem, args))

        return tool

    return [build(stem) for stem in SESSION_TOOLS]

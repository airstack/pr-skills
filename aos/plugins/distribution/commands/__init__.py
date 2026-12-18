"""One adapter for the utilities with private argument parsers."""

import click

from .. import run


def forward(module, description):
    @click.command(
        context_settings={"ignore_unknown_options": True},
        help=description
        + "\n\nUses the installed tool and preserves its output and exit status. "
        "Put -- before tool-specific options. Requires an unbound operator.\n\nExample\n  Forward -- --help for the tool's options.",
    )
    @click.argument("args", nargs=-1, type=click.UNPROCESSED)
    @click.pass_context
    def tool(ctx, args):
        workspace = ctx.obj
        if not workspace.managed or workspace.receiver:
            raise click.UsageError("use --operator from the installed checkout")
        ctx.exit(run(module, args))

    return tool


@click.group()
def session():
    """Analyze local sessions with the runtime tools.

    Example
      aos --operator events session analyze-aos-calls -- --help
    """


SESSION_TOOLS = (
    "analyze_aos_calls",
    "analyze_bash_tools",
    "analyze_echo_calls",
    "analyze_sed_calls",
    "analyze_transcripts",
    "analyze_wallclock",
    "compact_payback",
    "cost_whatif",
    "test_broker_usage",
)

for stem in SESSION_TOOLS:
    name = stem.replace("_", "-")
    session.add_command(
        forward(
            stem,
            "Run " + name + " on local session data.",
        ),
        name,
    )
report = forward("pr_report", "Generate or list private PR reports.")
report.name = "report"
commands = (report, session)

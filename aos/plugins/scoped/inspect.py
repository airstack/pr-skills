"""Optional reading list and standalone artifact generation."""

import click

from aos.core.enrollment import location
from aos.plugins.distribution import run
from aos.plugins.protocol import instructions, resolve, role_name

from .runtime import action, checkout


@action("protocol", write=False)
@click.argument("role")
def protocol(role):
    """Inspect shared pages without claiming work or registering a session."""
    key = role_name(role)
    return instructions(key, resolve(location(checkout()), key))


@action("pr.report", write=True)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def artifact(ctx, args):
    """Generate private PR reports. Use -- --help for report options."""
    ctx.exit(run("pr_report", args))

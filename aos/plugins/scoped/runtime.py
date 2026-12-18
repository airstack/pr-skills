"""Compose scoped commands with the approved extension snapshot for one call."""

from dataclasses import dataclass
from pathlib import Path

import click

from aos.core.api import Refused
from aos.core.enrollment import location
from aos.core.extensions import Selection, load
from aos.core.global_options import normalize
from aos.core.invocation import current
from aos.core.invocation.mount import mount, prepare


@dataclass(frozen=True)
class Checkout:
    root: Path
    caller: None = None
    receiver: bool = False
    history: bool = False

    def authority(self, **kwargs):
        raise Refused("scoped.no_managed_authority")


class Work(click.Group):
    def parse_args(self, ctx, args):
        expanded = []
        previous = None
        for index, value in enumerate(args):
            if value == "--":
                expanded.extend(args[index:])
                break
            if previous and value.isdecimal() and expanded[-1] != previous:
                expanded.append(previous)
            elif not value.isdecimal():
                previous = value if value in ("--refs", "--closes") else None
            expanded.append(value)
        return super().parse_args(ctx, normalize(self, expanded))

    def resolve_command(self, ctx, args):
        name, command, rest = super().resolve_command(ctx, args)
        return name, prepare(command, rest, ctx), rest


def action(path, *, write, editable=(), preview=False, existing_store=False):
    """Register a leaf with explicit effects and optional write preview.

    An existing-store leaf records into an events store only if one exists."""

    def decorate(callback):
        cmd = click.command(path.split(".")[-1])(callback)
        cmd.aos_path = cmd.aos_source = path
        cmd.aos_write = write
        cmd.aos_dry_run = preview
        cmd.aos_workflow = True
        cmd.aos_provider = "aos/scoped"
        cmd.aos_editable = editable
        cmd.aos_existing_store = existing_store
        return cmd

    return decorate


def checkout() -> Path:
    return click.get_current_context().obj.root


def preview() -> bool:
    return current().dry_run


def _installed_selection(root, leaves):
    # Keep managed command imports off the common path without extensions.
    if not (location(root).parent / "aos-extensions").exists():
        return Selection("", {}, {})
    from aos.cli import InstalledRoutes

    return load(root, dict(InstalledRoutes().managed_leaves()) | leaves)


def compose(root, actions, *, loader=_installed_selection):
    @click.group(cls=Work, context_settings={"help_option_names": ["-h", "--help"]})
    @click.option("--dry-run", is_flag=True)
    @click.option("--trace", is_flag=True)
    @click.option("--json", "json_output", is_flag=True)
    @click.option("--repo", metavar="OWNER/REPO")
    @click.option("--account", type=click.Choice(["current"]))
    @click.pass_context
    def work(ctx, **options):
        ctx.obj = Checkout(root)
        ctx.params["raw_json"] = False
        ctx.meta["scoped"] = True
        if selection:
            ctx.meta["selection"] = selection

    leaves = {}
    for cmd in actions:
        parent = work
        *parts, name = cmd.aos_path.split(".")
        for part in parts:
            parent = parent.commands.setdefault(part, click.Group(part))
        if name in parent.commands:
            raise ValueError(f"duplicate scoped route: {cmd.aos_path}")
        parent.add_command(cmd)
        leaves[cmd.aos_path] = cmd
    try:
        selection = loader(root, leaves)
    except (ValueError, Refused, OSError):
        click.echo(
            "Extensions unavailable. Using bundled actions. Inspect with aos setup check.",
            err=True,
        )
        selection = None
    return mount(work, selection) if selection else work

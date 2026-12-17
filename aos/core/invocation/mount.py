"""Mount one immutable selection on an invocation-local copy of the Click tree."""

from collections import ChainMap
from copy import copy

import click


class Extension(click.Command):
    def __init__(self, name, entry):
        super().__init__(
            name,
            help=entry.help,
            short_help=f"{entry.provider} — {entry.help.splitlines()[0] if entry.help else name}",
        )
        self.entry = entry
        self.aos_path = entry.route
        self.aos_write = entry.write
        self.aos_provider = entry.provider

    def get_help(self, ctx):
        return self.entry.formatted_help

    def materialize(self, preview):
        if preview and self.entry.write and not self.entry.dry_run:
            cmd = copy(self)
            cmd.context_settings = {
                "ignore_unknown_options": True,
                "allow_extra_args": True,
            }
            return cmd
        cmd = copy(self.entry.load())
        cmd.name = self.name
        cmd.aos_path = self.aos_path
        cmd.aos_write = self.aos_write
        cmd.aos_provider = self.aos_provider
        return cmd


def bundled(routes):
    return dict(routes.leaves())


def mount(root, selection):
    root = copy(root)
    root.commands = ChainMap({}, root.commands)
    for path, entry in selection.commands.items():
        parent = root
        *groups, leaf = path.split(".")
        for name in groups:
            group = parent.commands.get(name)
            if group is None:
                group = click.Group(name, help=f"Commands from {entry.provider}.")
            else:
                group = copy(group)
                group.commands = dict(group.commands)
            parent.commands[name] = group
            parent = group
        parent.commands[leaf] = Extension(leaf, entry)
    return root


def prepare(cmd, args, ctx):
    """Only wrap the selected branch. Never mutate the cached catalog."""
    if isinstance(cmd, Extension):
        cmd = cmd.materialize(ctx.params["dry_run"])
    cmd = copy(cmd)
    if isinstance(cmd, click.Group):
        if args and args[0] == "--":
            raise click.UsageError("Place -- after the command path.")
        if args and args[0] in cmd.commands:
            cmd.commands = dict(cmd.commands)
            cmd.commands[args[0]] = prepare(cmd.commands[args[0]], args[1:], ctx)
            return cmd
        if not cmd.invoke_without_command:
            return cmd
    if (
        ctx.params["trace"]
        or ctx.params["json_output"]
        or ctx.params["dry_run"]
        or ctx.meta.get("selection")
        or getattr(cmd, "aos_workflow", False)
    ):
        from .dispatcher import dispatch

        cmd.aos_handler = cmd.callback
        cmd.callback = lambda **kwargs: dispatch(click.get_current_context())
    return cmd

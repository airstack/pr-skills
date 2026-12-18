"""Static CLI ownership. Only import the command bundle selected by Click."""

import re
from collections.abc import Mapping
from copy import copy
from functools import cache
from importlib import import_module

import click

from .catalog import (
    ADVANCED,
    ROOTS,
    SUMMARIES,
    CatalogGroup,
    help_all,
    leaves,
    watch_group,
)
from .core.tracing import attach, instrument

__all__ = ["CatalogGroup", "Routes", "help_all", "source_root"]

# Each entry names a bundled module, its export and the exact top-level names.
# No config value or user input can choose an import path.
BUNDLES = (
    ("plugins.machine.commands", "host", "host"),
    ("plugins.fleet.commands", "fleet", "fleet"),
    ("plugins.state.commands", "state", "state"),
    ("plugins.events.commands", "commands", "activity events"),
    ("plugins.service.commands", "service", "service"),
    ("plugins.api.commands", "commands", "call rpc schema"),
    ("plugins.watch.commands", "commands", "ack status wait watch watch-mode"),
    ("plugins.controls.commands", "control", "control"),
    ("plugins.decisions.commands", "decision", "decision"),
    ("plugins.effects.commands", "effect", "effect"),
    ("plugins.handoff.commands", "handoff", "handoff"),
    ("plugins.inbox.commands", "inbox", "inbox"),
    ("plugins.protocol.commands", "protocol", "protocol"),
    ("plugins.retention.commands", "retention", "retention"),
    ("plugins.seats.commands", "seat", "seat"),
    ("plugins.capture.commands", "commands", "inspect import"),
    ("plugins.distribution.commands", "commands", "report session"),
    ("plugins.issues.commands", "commands", "issue"),
    ("plugins.project.commands", "commands", "pr project"),
    ("plugins.runtime.commands", "commands", "hook models runtime setup"),
    ("plugins.supervision.commands", "commands", "switch quiet"),
    ("plugins.telemetry.commands", "commands", "telemetry"),
    ("plugins.workspace.commands", "commands", "workspace"),
    ("plugins.board.commands", "board", "board"),
    ("plugins.landing.commands", "landing", "landing"),
    ("plugins.migration.commands", "migration", "migration"),
    ("plugins.reports.commands", "reports", "reports"),
    ("plugins.rounds.commands", "review", "review"),
    ("plugins.scheduler.commands", "scheduler", "scheduler"),
    ("plugins.tags.commands", "tag", "tag"),
    ("plugins.threads.commands", "thread", "thread"),
)


# Longest component prefix wins. Keep operations, argument parsing and old
# spellings intact while sharing help groups across the original providers.
MOUNTS = {
    "review": "pr.review",
    "pr.review-package": "pr.review.package",
    "tag": "pr.publish",
    "landing": "pr.landing",
    "thread.guard": "pr.landing.guard",
    "report": "pr.report",
    "ack": "watch.ack",
    "wait": "watch.wait",
    "status": "watch.status",
    "watch-mode": "watch.mode",
    "quiet": "watch.quiet",
    "switch": "watch.overdue",
    "handoff": "seat.handoff",
    "thread.done": "seat.done",
    "reports": "seat.report",
    "board.inbox": "board.orders",
    "project.status": "fleet.status",
    "scheduler": "fleet.assignment",
    "scheduler.sync": "fleet.sync",
    "control.hold": "fleet.hold",
    "control.release": "fleet.release",
    "decision": "fleet.decision",
    "models": "fleet.models",
    "effect": "fleet.effect",
    "host.enroll": "machine.enroll",
    "runtime.inspect": "machine.inspect",
    "runtime.hooks": "machine.hooks",
    "migration": "state.migrate",
    "retention": "state.prune",
    "activity": "events.summary",
    "telemetry": "events.telemetry",
    "session": "events.session",
    "call": "api.call",
    "rpc": "api.serve",
    "schema": "api.schema",
}

# New commands mount directly. There is no legacy root for these.
DIRECT = {
    "api.list": "list_ops",
    "seat.whoami": "whoami",
    "fleet.check": "check",
}

# Include only audited reads. Even a query that can bootstrap an offline
# workspace, populate a cache or create a socket directory counts as a write.
READ_ONLY = frozenset(
    [
        "api.list",
        "api.schema",
        "board.pending",
        "events.read",
        "events.trace",
        "events.summary",
        "events.telemetry.events",
        "events.telemetry.status",
        "fleet.status",
        "fleet.check",
        "inspect",
        "seat.inventory",
        "seat.whoami",
        "machine.hooks",
        "machine.inspect",
        "pr.closing-intent",
        "pr.collisions",
        "pr.known-red",
        "pr.stack",
        "pr.status",
        "pr.sweep",
        "pr.review.classification",
        "pr.review.status",
        "pr.review.verify",
        "pr.landing.ready",
        "setup.check",
        "setup.explain",
        "setup.version",
        "watch.quiet.status",
    ]
)


def canonical(source):
    base, dot, rest = source.partition(".")
    return MOUNTS.get(source, MOUNTS.get(base, base) + dot + rest)


BOOTSTRAP = {
    tuple(dest.split(".")): src.partition(".")[0] for src, dest in MOUNTS.items()
}
BOOTSTRAP[("api", "list")] = "schema"


def source_root(args):
    """Identify the original bootstrap policy before any workspace is opened."""
    for n in range(min(len(args), 3), 0, -1):
        if owner := BOOTSTRAP.get(tuple(args[:n])):
            return owner
    return args[0] if args else None


def annotate(command, source):
    """Describe an old spelling and its canonical equivalent exactly once."""
    path = canonical(source)
    command.aos_path = path
    command.aos_source = source
    command.aos_provider = "aos/" + source.partition(".")[0]
    if isinstance(command, click.Group):
        for key, child in command.commands.items():
            annotate(child, source + "." + key)
        return
    command.aos_write = getattr(command, "aos_write", path not in READ_ONLY)
    if summary := SUMMARIES.get(path):
        command.short_help = summary
    if command.help:
        original = source.replace(".", " ")
        canonical_words = path.replace(".", " ")
        help_text = command.help.replace(r"\b" + "\n", "\b\n")
        # Installed launchers derive the binding from the session environment.
        help_text = re.sub(r"\baos --as \S+ \S+ ", "aos ", help_text)
        command.help = "\n".join(
            line.replace(original, canonical_words, 1)
            if line.lstrip().startswith("aos ") and canonical_words not in line
            else line
            for line in help_text.splitlines()
        ).replace(
            "Forward -- --help for the tool's options.",
            f"aos --operator {canonical_words} -- --help",
        )


@cache
def load(module, export, names):
    items = getattr(import_module("." + module, __package__), export)
    if isinstance(items, click.Command):
        items = (items,)
    commands = {command.name: command for command in items}
    if len(commands) != len(items) or set(commands) != set(names.split()):
        raise RuntimeError(f"command inventory mismatch in {module}")
    attach(click.Group(commands=commands))
    for name, command in commands.items():
        annotate(command, name)
    return commands


def group(path, default=None):
    title = (ROOTS | ADVANCED | SUMMARIES).get(path, default)
    if not title:
        raise RuntimeError(f"unknown group {path}")
    name = path.split(".")[-1]
    cmd = CatalogGroup(
        name,
        help=title + "\n\n\b\nExample\n  aos " + path.replace(".", " ") + " --help",
        hidden=path in ADVANCED,
    )
    cmd.aos_path = path
    return cmd


def mount(parent, path, command, summary):
    key, dot, rest = path.partition(".")
    if dot:
        if key not in parent.commands:
            parent.add_command(group(parent.aos_path + "." + key, summary))
        mount(parent.commands[key], rest, command, summary)
        return
    if key in parent.commands:
        raise RuntimeError(f"duplicate command {command.aos_path}")
    cmd = copy(command)
    cmd.name = key
    cmd.aos_history_name = cmd.aos_path
    cmd.hidden = cmd.aos_path == "watch.wait"
    if cmd.aos_path == "seat.done":
        # The legacy action already only checks readiness.
        cmd.params = [
            *cmd.params,
            click.Option(
                ["--check"],
                is_flag=True,
                expose_value=False,
                help="Inspect readiness without retiring this seat.",
            ),
        ]
    parent.add_command(cmd)


class Routes(Mapping):
    """Index canonical roots. Resolve old spellings without advertising aliases."""

    def __init__(self):
        self.owners = {}
        self.sources = {name: [] for name in ROOTS | ADVANCED}
        self.loaded = {}
        for bundle in BUNDLES:
            for name in bundle[2].split():
                if name in self.owners:
                    raise RuntimeError(f"duplicate command {name}")
                self.owners[name] = bundle
                if name in self.sources:
                    self.sources[name].append(name)
        for src, dest in MOUNTS.items():
            name = src.partition(".")[0]
            roots = self.sources[dest.partition(".")[0]]
            if name not in roots:
                roots.append(name)

    def __len__(self):
        return len(self.sources)

    def __iter__(self):
        return iter(self.sources)

    def leaves(self):
        yield from leaves(click.Group(commands=self))

    def original(self, name):
        return load(*self.owners[name])[name]

    def __getitem__(self, name):
        if name not in self.sources:
            return self.original(name)
        if name not in self.loaded:
            self.loaded[name] = self.build(name)
        return self.loaded[name]

    def build(self, name):
        if name == "read":
            from .plugins.scoped.read import read

            return read
        if name in ("inspect", "import", "hook", "protocol"):
            return self.original(name)
        if name == "watch":
            parent = watch_group(self.original(name))
            parent.aos_path = parent.aos_source = "watch"
            parent.aos_write = True
            parent.aos_provider = "aos/watch"
        else:
            parent = group(name)
        for source in self.sources[name]:
            if source == "watch":
                continue
            original = self.original(source)
            items = (
                original.commands.values()
                if isinstance(original, click.Group)
                else [original]
            )
            for item in items:
                root, _, path = item.aos_path.partition(".")
                if root == name:
                    mount(parent, path, item, original.get_short_help_str(120))
                    if source == name and path != item.aos_source.partition(".")[2]:
                        alias = copy(item)
                        alias.hidden = alias.aos_alias = True
                        parent.add_command(alias)
        for route, module in DIRECT.items():
            root, _, path = route.partition(".")
            if root == name:
                item = getattr(
                    import_module(
                        ".plugins.introspection.commands." + module, __package__
                    ),
                    module,
                )
                item = copy(item)
                annotate(item, route)
                item.callback = instrument(item.callback, route)
                item.aos_provider = "aos/introspection"
                mount(parent, path, item, None)
        return parent

"""The public command tree. A group is a workflow, independent of its providers."""

from collections.abc import Iterator

import click

SECTIONS = {
    "Work": {
        "read": "Read numbered files, line ranges and search matches.",
        "pr": "Inspect, review, publish and land pull requests.",
        "issue": "Inspect, claim, draft and link issues.",
        "workspace": "Manage worktrees, files and scratch space.",
    },
    "Coordination": {
        "watch": "Wait for work and acknowledge notifications.",
        "inbox": "Exchange private messages.",
        "seat": "Manage agent identities, handoffs and session reports.",
        "board": "Publish and read fleet orders and lane reports.",
        "fleet": "Coordinate assignments, decisions and controls.",
        "protocol": "Inspect and record required role instructions.",
    },
    "Operations": {
        "machine": "Enroll this host and inspect the local runtime.",
        "service": "Manage shared background services.",
        "state": "Inspect, repair and migrate current state.",
        "events": "Read and maintain diagnostic history.",
        "setup": "Check and manage this installation.",
    },
}
ADVANCED = {
    "api": "Inspect and call typed operations.",
    "hook": "Receive installed harness events.",
    "inspect": "Inspect an offline observation capture.",
    "import": "Import a capture into an offline workspace.",
}
ROOTS = {name: desc for section in SECTIONS.values() for name, desc in section.items()}
GROUPS = {
    "pr": {
        "Inspect": "status brief sweep stack collisions closing-intent known-red resolution",
        "Act": "review publish landing report",
    },
    "pr.landing": {
        "Queue": "ready select incident",
        "Grant and pull request": "run guard status enqueue withdraw claim renew gates begin merge reconcile advance release",
    },
}
SUMMARIES = {
    "pr.review": "Classify, package, plan, attest and verify.",
    "pr.publish": "Post a public finding, verdict, signoff or hold.",
    "pr.landing": "Manage the queue, merger grant and merge.",
    "pr.report": "Generate or list private PR reports.",
    "fleet.assignment": "Reserve, dispatch and release work.",
    "watch.ack": "Acknowledge a delivery. Mail and orders stay unread.",
    "inbox.ack": "Acknowledge private mail by message ID.",
    "board.orders": "List outstanding orders for the current lane.",
}


def help_all(ctx, param, value):
    if value and not ctx.resilient_parsing:
        ctx.meta["help_all"] = True
        click.echo(ctx.get_help())
        ctx.exit()


def leaves(group) -> Iterator[tuple[str, click.Command]]:
    """Enumerate canonical leaf contracts, including the watch default."""
    for cmd in group.commands.values():
        if getattr(cmd, "aos_alias", False):
            continue
        if not isinstance(cmd, click.Group) or cmd.invoke_without_command:
            yield cmd.aos_path, cmd
        if isinstance(cmd, click.Group):
            yield from leaves(cmd)


class CatalogGroup(click.Group):
    """Format root help from static summaries without importing any handlers."""

    def format_commands(self, ctx, formatter):
        def section(title, rows):
            if rows:
                with formatter.section(title):
                    formatter.write_dl(rows)

        if ctx.parent is None:
            formatter.write_paragraph()
            formatter.write_text("Commands by task")
            for title, summaries in SECTIONS.items():
                section(title, list(summaries.items()))
            if ctx.meta.get("help_all"):
                section("API, harness and offline", list(ADVANCED.items()))
            extras = self.commands.keys() - ROOTS.keys() - ADVANCED.keys()
            if extras:
                section("Repository", self._rows(sorted(extras)))
            return
        sections = GROUPS.get(self.aos_path)
        if not sections:
            return super().format_commands(ctx, formatter)
        remaining = set(self.commands)
        for title, names in sections.items():
            section(title, self._rows(names.split()))
            remaining.difference_update(names.split())
        section("Repository", self._rows(sorted(remaining)))

    def _rows(self, names):
        return [
            (name, cmd.get_short_help_str(60))
            for name in names
            if (cmd := self.commands.get(name)) and not cmd.hidden
        ]


class Watch(CatalogGroup):
    """No positional argument on the default action. Keep old scoped calls valid."""

    def parse_args(self, ctx, args):
        # Old "watch pr/7" is unambiguous. An arbitrary word must never turn
        # into a subscription when a user misspells a notification command.
        if args and args[0].startswith(("pr/", "seat/", "lane/")):
            args = ["--scope", *args]
        return super().parse_args(ctx, args)

    def resolve_command(self, ctx, args):
        for key in ctx.params:
            if ctx.get_parameter_source(key) == click.core.ParameterSource.COMMANDLINE:
                ctx.fail("Use wait options only with the default wait.")
        return super().resolve_command(ctx, args)


def watch_group(watch):
    @click.pass_context
    def arm(ctx, **params):
        if ctx.invoked_subcommand is None:
            # Invoking the Command would create a new Click context and
            # lose whether the caller supplied --timeout (including zero).
            return ctx.invoke(watch.callback, **params)

    return Watch(
        "watch",
        callback=arm,
        invoke_without_command=True,
        params=[
            click.Option(["--scope"], help="Use seat/NAME, lane/NAME or pr/NUMBER."),
            *[param for param in watch.params if isinstance(param, click.Option)],
        ],
        help="Wait for work. Omit --scope for your own seat and coordinator lane. "
        "The shared watcher starts as needed. Use --timeout 0 to check once."
        "\n\n\b\nExample\n  aos watch --scope pr/7 --timeout 30",
    )

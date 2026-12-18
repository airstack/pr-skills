"""Compose bundled commands once. Help does not open the workspace."""

import os
import sqlite3
from copy import copy
from pathlib import Path

import click
import msgspec

from .core.api import Caller, Refused
from .core.context import Workspace
from .core.enrollment import inspect, location
from .core.global_options import normalize, route_help
from .core.identity import OPERATOR
from .core.local_config import diagnostics
from .plugins import decode
from .plugins.board.repository import lookup
from .routes import CatalogGroup, Routes, help_all, source_root


class InstalledRoutes(Routes):
    """Validate extensions against the leaves reachable through the launcher."""

    def __init__(self):
        from .installed import WORK

        super().__init__()
        # Exclude both canonical roots and fallback lookups. Otherwise a
        # scoped extension can be mounted inside a shadowed managed leaf.
        for name in {*WORK, "policy"}:
            self.sources.pop(name, None)
            self.owners.pop(name, None)

    def managed_leaves(self):
        yield from super().leaves()

    def leaves(self):
        from .plugins.scoped.commands import actions

        yield from self.managed_leaves()
        for cmd in actions():
            yield cmd.aos_path, cmd


class Root(CatalogGroup):
    """Resolve command-only help before opening a checkout or authenticating."""

    def parse_args(self, ctx, args):
        return super().parse_args(ctx, normalize(self, args))

    def _selected(self, ctx, *, recovery=False):
        repo = ctx.params.get("repo_root")
        if not repo:
            return self
        try:
            common = location(repo).parent
        except Refused:
            # Help is available before git init. Actual calls check enrollment in cli().
            return self
        if (common / "aos-extensions").exists():
            from .core.extensions import load
            from .core.invocation.mount import bundled, mount

            try:
                selection = load(repo, bundled(self.commands))
            except (OSError, ValueError) as exc:
                if not recovery:
                    raise click.ClickException(
                        "Extension index unavailable. Run aos setup check and reactivate the reviewed digest."
                    ) from exc
                click.echo(
                    "Extension index unavailable. Using bundled commands. Run aos setup check.",
                    err=True,
                )
                return self
            ctx.meta["selection"] = selection
            return mount(self, selection)
        return self

    def get_help(self, ctx):
        selected = self._selected(ctx, recovery=True)
        return CatalogGroup.get_help(selected, ctx)

    def resolve_command(self, ctx, args):
        from .core.invocation.mount import prepare

        ctx.meta["source_root"] = source_root(args)
        if args[:2] == ["protocol", "files"]:
            del args[1]  # Compatibility with the pre-release command.
        if args[:1] == ["protocol"] and ctx.params.get("operator"):
            ctx.meta["source_root"] = "setup"
        ctx.meta["inspection"] = args[:2] in (
            ["state", "describe"],
            ["state", "export"],
        )
        # Unbound inspection always uses bundled readers, without repository hooks.
        ctx.meta["observer"] = bool(
            ctx.params.get("repo_root")
            and not ctx.params.get("actor")
            and not ctx.params.get("operator")
            and not os.getenv("AOS_SEAT")
            and (
                args[:2] in (["fleet", "status"], ["seat", "inventory"])
                or args[:3] == ["service", "watcher", "status"]
            )
        )
        ctx.meta["fleet_reset"] = args[:2] == ["fleet", "reset"]
        if (
            args
            and not ctx.meta["fleet_reset"]
            and not ctx.meta["observer"]
            and args[0]
            not in {
                "setup",
                "service",
                "state",
                "events",
                "api",
                "hook",
            }
        ):
            recovery = args[-1] in ("--help", "-h") or ctx.meta["source_root"] in (
                "control",
                "switch",
            )
            ctx.command = self._selected(ctx, recovery=recovery)
            selection = ctx.meta.get("selection")
            if selection:
                ctx.meta["repo_command"] = any(
                    args[: len(parts)] == parts
                    for path in selection.commands
                    if (parts := path.split("."))
                )
        if args and args[-1] in ("--help", "-h"):
            command, context = ctx.command, ctx
            for name in args[:-1]:
                if not isinstance(command, click.Group) or name not in command.commands:
                    break
                command = command.commands[name]
                context = click.Context(command, info_name=name, parent=context)
            else:
                click.echo(context.get_help())
                ctx.exit()
        ctx.meta["route_help"] = route_help(ctx.command, args)
        name, cmd, rest = CatalogGroup.resolve_command(ctx.command, ctx, args)
        if name == "protocol":
            with cmd.make_context(name, rest.copy(), parent=ctx) as parsed:
                ctx.meta["seat_start"] = bool(
                    parsed.params.get("bind_seat") or parsed.params.get("skill_version")
                )
        return name, prepare(cmd, rest, ctx), rest


@click.group(cls=Root, context_settings={"help_option_names": ["-h", "--help"]})
@click.option(
    "--help-all",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=help_all,
    help="Show API, harness and offline commands.",
)
@click.option(
    "--trace", is_flag=True, help="Run normally and report the invocation steps."
)
@click.option(
    "--dry-run", is_flag=True, help="Trace a preview without writes or service startup."
)
@click.option(
    "--raw-json",
    is_flag=True,
    envvar="AOS_RAW_JSON",
    help="Keep the original command payload for existing scripts.",
)
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    help="Emit one structured result including guidance.",
)
@click.option(
    "--workspace",
    default="demo",
    show_default=True,
    metavar="NAME",
    help="Alphanumeric name under local/. Use one per fleet and capture window.",
)
@click.option(
    "--history",
    is_flag=True,
    help="Log outcomes to disposable events.sqlite for this call.",
)
@click.option(
    "--as",
    "actor",
    nargs=2,
    metavar="SEAT EXECUTION",
    help="Use a bound local seat for domain calls. Default is the offline operator.",
)
@click.option(
    "--repo-root",
    is_eager=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Use an enrolled Git repository.",
)
@click.option(
    "--operator",
    is_flag=True,
    help="Explicit local operator mode for an enrolled repository.",
)
@click.pass_context
def cli(
    ctx,
    workspace,
    history,
    actor,
    repo_root,
    operator,
    trace,
    dry_run,
    json_output,
    raw_json,
):
    """Run fleet operations. The default workspace is offline.

    Global options can go anywhere before --. Use --option=VALUE for
    literal values that look like flags. Run COMMAND --help for examples.
    GitHub board publication requires --publish. Captures are never executed.

    \b
    Try it
      aos pr --help
      aos --dry-run fleet hold --help
      aos watch --scope pr/7 --timeout 0
    """
    history = (history or os.environ.get("AOS_HISTORY") == "yes") and not dry_run
    if not workspace.isalnum():
        raise click.BadParameter("use an alphanumeric name", param_hint="--workspace")
    root = Path(__file__).resolve().parents[1] / "local" / workspace

    def registry(raw):
        from .bundle import registry as load

        return load(raw)

    if repo_root:
        binding = (os.getenv("AOS_SEAT"), os.getenv("AOS_EXECUTION"))
        if any(binding):
            if (
                not all(binding)
                or (actor and actor != binding)
                or binding == ("operator", "local")
            ):
                raise click.UsageError("incomplete or mismatched seat binding")
            actor = binding
    if actor and operator:
        raise click.UsageError("choose either --operator or --as")
    caller = (
        msgspec.convert(dict(zip(("seat", "execution"), actor)), Caller)
        if actor
        else OPERATOR
    )
    if repo_root is None:
        ctx.obj = Workspace(root, decode, history, registry, caller)
        return
    if ctx.get_parameter_source("workspace") == click.core.ParameterSource.COMMANDLINE:
        raise click.UsageError("choose --workspace or --repo-root")
    source = ctx.meta["source_root"]
    hook = source == "hook"
    observer = ctx.meta["observer"]
    if (
        not observer
        and not operator
        and not actor
        and not hook
        and not ctx.meta.get("seat_start")
    ):
        raise click.UsageError(
            "Supply AOS_SEAT and AOS_EXECUTION for your assigned seat, or use --operator for unbound inspection. "
            f"See {ctx.meta['route_help']}."
        )
    repo = node = None
    try:
        root = location(repo_root)
        from .core.reset import lock

        # A reset takes the exclusive lock. Hold other calls through external I/O.
        if ctx.meta.get("fleet_reset"):
            history = False
        else:
            ctx.meta["fleet_lock_fd"] = ctx.with_resource(lock(root.parent))
        if (
            ctx.meta.get("repo_command")
            and operator
            and not (root / "managed").exists()
        ):
            # Standalone extensions may run before enrollment. Authority access still refuses.
            source = "setup"
            ctx.meta["standalone"] = True
        if source not in {
            "fleet",
            "host",
            "setup",
            "schema",
            "read-files",
            "runtime",
            "migration",
            "report",
            "session",
        }:
            config = root / "plugins.json"
            selected = registry(config.read_bytes() if config.exists() else None)
            repo, node = inspect(root, None if ctx.meta["inspection"] else selected.pin)
            if "AOS_HISTORY" not in os.environ:
                history = (history or diagnostics(root)) and not dry_run
    except (Refused, OSError, ValueError, sqlite3.Error):
        if hook:
            ctx.exit(0)
        raise
    ctx.obj = Workspace(
        root,
        decode,
        history and not observer,
        registry,
        caller,
        True,
        repo,
        node,
        lookup,
        observer,
    )

    if actor and source not in {"hook", "protocol", "setup"}:
        from .plugins.protocol.commands import warn_stale

        warn_stale(ctx.obj)


cli.commands = Routes()


def main(*, installed=False):
    command = cli
    if installed:
        command = copy(cli)
        command.commands = InstalledRoutes()
    try:
        command(prog_name="aos")
    except Refused as exc:
        raise SystemExit(str(exc)) from exc
    except sqlite3.Error as exc:
        click.echo(f"Storage unavailable ({type(exc).__name__})", err=True)
        raise SystemExit(2) from exc
    except msgspec.DecodeError as exc:
        click.echo("Invalid caller or workspace configuration.", err=True)
        raise SystemExit(2) from exc
    except (ValueError, OSError) as exc:
        click.echo(
            f"Workspace unavailable: {exc}. Check the source manually.", err=True
        )
        raise SystemExit(2) from exc

import click

from aos.core.context import emit
from aos.core.extensions import load
from aos.core.invocation.mount import bundled


@click.command()
@click.argument("route", required=False)
@click.pass_context
def explain(ctx, route):
    """Show the active providers and hook order without executing a plugin.

    Example
      aos setup explain pr.landing.merge
    """
    root = ctx.find_root()
    repo = root.params.get("repo_root")
    catalog = bundled(root.command.commands)
    try:
        selection = load(repo, catalog) if repo else None
    except (OSError, ValueError):
        emit({"active": "damaged", "next": "aos setup check"})
        ctx.exit(2)
    commands = selection.commands if selection else {}
    hooks = selection.hooks if selection else {}
    paths = {cmd.aos_path for cmd in catalog.values()} | set(commands)
    if route:
        if route not in paths:
            raise click.BadParameter("unknown canonical command")
        paths = {route}
    result = {}
    for path in sorted(paths):
        entry = commands.get(path)
        cmd = catalog.get(path)
        result[path] = {
            "provider": entry.provider
            if entry
            else getattr(cmd, "aos_provider", "bundled"),
            "write": entry.write if entry else cmd.aos_write,
            "dry_run": entry.dry_run if entry else getattr(cmd, "aos_dry_run", False),
            "hooks": [
                {
                    "phase": h.phase,
                    "provider": h.provider,
                    "write": h.write,
                    "dry_run": h.dry_run,
                }
                for h in hooks.get(path, ())
            ],
            "children": getattr(cmd, "aos_children", ()),
            "codes": getattr(cmd, "aos_codes", ()),
        }
    emit({"active": selection.digest if selection else "", "commands": result})

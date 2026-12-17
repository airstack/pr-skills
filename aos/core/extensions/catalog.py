"""Resolve command ownership without importing repository code."""

from dataclasses import dataclass

import click

from . import manifest


@dataclass(frozen=True)
class Binding:
    route: str
    provider: str
    phase: str
    source: str
    env: tuple[str, ...]


def contract(command):
    """Only the interface participates. Help copy and callback names may change."""
    info = command.to_info_dict(click.Context(command))
    return {
        "params": [
            {
                key: value
                for key, value in p.items()
                if key not in {"help", "envvar", "prompt"}
            }
            for p in info["params"]
        ],
        "authority": getattr(command, "aos_authority", None),
        "result": getattr(command, "aos_result", None),
        "write": getattr(command, "aos_write", True),
        "dry_run": getattr(command, "aos_dry_run", False),
    }


def providers(commands, hooks, bundled, replace):
    """Validate mounts against the actual runtime, including released aliases."""
    routes = set(bundled) | set(commands)
    # Legacy prefixes remain reserved until their invisible aliases retire.
    canonical = {getattr(cmd, "aos_path", name) for name, cmd in bundled.items()}
    aliases = {
        getattr(cmd, "aos_source", name) for name, cmd in bundled.items()
    } - canonical

    def prefixes(route):
        parts = route.split(".")
        return {".".join(parts[:i]) for i in range(1, len(parts))}

    groups = set().union(*(prefixes(name) for name in routes | aliases))
    reserved = {a.partition(".")[0] for a in aliases} - {
        k.partition(".")[0] for k in canonical
    }
    decisions = {}
    for name, paths in commands.items():
        if name in aliases or name.partition(".")[0] in reserved:
            raise ValueError(f"reserved alias: {name}")
        if name in groups or prefixes(name).intersection(routes | aliases):
            raise ValueError(f"command hides a leaf or group: {name}")
        candidates = [b.provider for b in paths]
        if name in bundled:
            original = bundled[name]
            if getattr(original, "aos_path", name) != name or not getattr(
                original, "aos_replaceable", False
            ):
                raise ValueError(f"{name} cannot be replaced, remount {candidates[0]}")
            candidates.append(original.aos_provider)
        if len(candidates) > 1:
            decisions[name] = tuple(candidates)
            if replace.get(name) != decisions[name]:
                raise ValueError(
                    f"{name} collision: {', '.join(candidates)}. Review replace or remount."
                )
    if decisions != replace:
        raise ValueError("stale replacement approval")
    for name in hooks:
        if name not in routes or (
            name in bundled and getattr(bundled[name], "aos_path", name) != name
        ):
            raise ValueError(f"unknown canonical hook target: {name}")


def resolve(config, packages, bundled):
    commands, hooks = {}, {}
    for plugin, files in packages.values():
        for route, source in manifest.commands(plugin, files):
            binding = Binding(route, plugin.name, "command", source, plugin.env)
            commands.setdefault(route, []).append(binding)
        for route, phase, source in manifest.hooks(plugin, files):
            binding = Binding(route, plugin.name, phase, source, plugin.env)
            hooks.setdefault(route, []).append(binding)
    providers(commands, hooks, bundled, config.replace)
    return commands, hooks

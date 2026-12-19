"""Static registration. Nothing in a candidate checkout is executed here."""

import ast
import json
import re
import sys
from pathlib import Path
from typing import Literal

import msgspec

from ..api import Wire

SEGMENT = r"[a-z][a-z0-9-]*"
PROTECTED = {"config", "setup", "service", "state", "events", "api", "launcher", "hook"}
CONFIG = "config/config.jsonc"


class Configuration(Wire):
    plugins: tuple[str, ...]
    replace: dict[str, tuple[str, ...]] = msgspec.field(default_factory=dict)


class Hook(Wire):
    command: str
    before: str | None = None
    after: str | None = None


class Plugin(Wire):
    name: str
    version: str
    api: Literal[1]
    commands: dict[str, str] = msgspec.field(default_factory=dict)
    hooks: tuple[Hook, ...] = ()
    env: tuple[str, ...] = ()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate manifest key")
    return result


def _parse(data, schema):
    return msgspec.convert(json.loads(data, object_pairs_hook=_unique), schema)


def relative(value):
    """Do not normalize away an invalid path before validating it."""
    if "\\" in value or any(p in ("", ".", "..") for p in value.split("/")):
        raise ValueError(f"invalid extension path: {value}")
    return Path(value)


def _path(root, name):
    path = root
    for part in relative(name).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"symlink in extension path: {name}")
    return path


def _check_imports(data, name):
    try:
        tree = ast.parse(data, filename=name)
    except SyntaxError as exc:
        raise ValueError(f"invalid module {name} at line {exc.lineno}") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module]
            if node.module == "aos" and all(a.name == "sdk" for a in node.names):
                continue
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        else:
            continue
        for module in names:
            if (
                module != "aos.sdk"
                and module.split(".")[0] not in sys.stdlib_module_names
            ):
                raise ValueError(
                    f"{name}: use the standard library or aos.sdk, not {module}"
                )


def _files(directory, *, validate=True):
    if not directory.is_dir():
        raise ValueError("missing plugin directory")
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("plugin must contain only directories and regular files")
        if (
            path.is_dir()
            or "__pycache__" in path.relative_to(directory).parts
            or path.suffix == ".pyc"
        ):
            continue
        name = path.relative_to(directory).as_posix()
        data = path.read_bytes()
        if name.endswith(".py") and any(
            "." in part for part in Path(name).with_suffix("").parts
        ):
            raise ValueError(f"ambiguous module path: {name}")
        if validate and name.endswith(".py"):
            _check_imports(data, name)
        yield name, data


def allowed_env(key):
    return bool(re.fullmatch("[A-Z][A-Z0-9_]*", key)) and not re.search(
        r"^(AOS|GIT|GH|PYTHON|LD|DYLD|SSH|BASH|XDG|AWS_)|PATH|HOME|TOKEN|SECRET|PASS|CREDENTIAL|KEY|^(ENV|SHELL|VIRTUAL_ENV)$|AUTH",
        key,
    )


def _validate(plugin, directory):
    if (
        not re.fullmatch(rf"{SEGMENT}(/{SEGMENT})?", plugin.name)
        or directory != f"plugins/{plugin.name}"
    ):
        raise ValueError("plugin name must match its directory")
    if plugin.name.startswith("aos/") or plugin.name == "aos":
        raise ValueError("reserved package name")
    if not plugin.version.strip() or not (plugin.commands or plugin.hooks):
        raise ValueError("plugin needs a version and commands or hooks")
    for key in plugin.env:
        if not allowed_env(key):
            raise ValueError(f"protected environment key: {key}")


def read(root, *, validate=True):
    """Snapshot just the declared packages, including helpers and scripts."""
    if root.is_symlink():
        raise ValueError("invalid extension root")
    path = _path(root, CONFIG)
    if not path.exists():
        return Configuration(()), {}, {}
    from aos.core import jsonc

    data = jsonc.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("invalid repository config")  # noqa: TRY004
    extensions = data.get("extensions", {})
    if not isinstance(extensions, dict) or extensions.keys() - {"plugins", "replace"}:
        raise ValueError("invalid extensions")
    extensions.setdefault("plugins", [])
    config = msgspec.convert(extensions, Configuration)
    raw = json.dumps({"schema": 1, "extensions": extensions}, sort_keys=True).encode()
    _path(root, "runtime")
    if len(set(config.plugins)) != len(config.plugins):
        raise ValueError("duplicate plugin directory")
    packages = {}
    for directory in config.plugins:
        if not re.fullmatch(rf"plugins/{SEGMENT}(/{SEGMENT})?", directory):
            raise ValueError("invalid plugin directory")
        if any(other.startswith(directory + "/") for other in config.plugins):
            raise ValueError("overlapping plugin directories")
        files = dict(_files(_path(root, directory), validate=validate))
        if "plugin.json" not in files:
            raise ValueError("missing plugin.json")
        plugin = _parse(files["plugin.json"], Plugin)
        _validate(plugin, directory)
        packages[plugin.name] = (plugin, files)
    return config, packages, {CONFIG: raw}


def _route(name):
    if not re.fullmatch(rf"{SEGMENT}(\.{SEGMENT})*", name):
        raise ValueError(f"invalid extension route: {name}")
    if name.split(".")[0] in PROTECTED or name == "fleet.reset":
        raise ValueError(f"protected route: {name}")
    return name


def commands(plugin, files):
    seen = set()
    for mount, source in plugin.commands.items():
        _route(mount)
        base = relative(source.removesuffix("/"))
        if base.parts[0] != "commands":
            raise ValueError("command modules must live under commands/")
        found = False
        for name in files:
            if not name.endswith(".py") or not Path(name).is_relative_to(base):
                continue
            if any(part.startswith("_") for part in Path(name).parts):
                continue
            parts = (
                ()
                if source == name
                else Path(name).with_suffix("").relative_to(base).parts
            )
            segments = [p.replace("_", "-") for p in parts]
            if any(not re.fullmatch(SEGMENT, p) for p in segments):
                raise ValueError(f"invalid command module: {name}")
            route = _route(".".join([mount, *segments]))
            if route in seen:
                raise ValueError(f"duplicate command: {route}")
            seen.add(route)
            found = True
            yield route, name
        if not found:
            raise ValueError(f"no commands at {source}")


def hooks(plugin, files):
    for hook in plugin.hooks:
        if not hook.before and not hook.after:
            raise ValueError("hook requires a before or after module")
        for phase, source in (("before", hook.before), ("after", hook.after)):
            if source is not None:
                if (
                    relative(source).parts[0] != "hooks"
                    or not source.endswith(".py")
                    or source not in files
                ):
                    raise ValueError(f"missing hook module: {source}")
                yield _route(hook.command), phase, source

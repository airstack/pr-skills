"""Trusted local command extensions, independent of fleet enrollment and state."""

import fcntl
import inspect
import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import click

from aos.core import layout

from ..api import encode
from ..local_config import primary
from ..location import location
from . import manifest
from .catalog import Binding, contract, providers
from .catalog import bindings as plugin_bindings
from .modules import Package


@dataclass(frozen=True)
class Entry(Binding):
    package: Package
    write: bool
    dry_run: bool
    help: str
    formatted_help: str
    fields: tuple[str, ...]

    @property
    def root(self):
        return self.package.root

    def load(self):
        handler = _handler(self.package, self)
        if (self.write, self.dry_run) != (
            getattr(handler, "aos_write", True),
            getattr(handler, "aos_dry_run", False),
        ):
            raise ValueError("extension policy differs from the approved index")
        return handler

    def script(self, relative):
        path = self.root / manifest.relative(relative)
        if (
            not path.resolve().is_relative_to(self.root)
            or not os.access(path, os.X_OK)
            or relative not in self.package.hashes
        ):
            raise ValueError("unapproved script")
        if sha256(path.read_bytes()).hexdigest() != self.package.hashes[relative]:
            raise ValueError("script differs from the approved index")
        return path


@dataclass(frozen=True)
class Selection:
    digest: str
    commands: dict[str, Entry]
    hooks: dict[str, tuple[Entry, ...]]


def _handler(package, binding):
    try:
        fn = getattr(package.module(binding.source), binding.phase)
    except Exception as exc:
        raise ValueError(
            f"{binding.provider}: cannot load {binding.phase} from {binding.source}"
        ) from exc
    if binding.phase == "command":
        from aos.cli import cli
        from aos.core.global_options import options

        if not isinstance(fn, click.Command) or isinstance(fn, click.Group):
            raise ValueError(f"{binding.route} must export one Click command")
        if overlap := options(fn).keys() & options(cli).keys():
            raise ValueError(f"{binding.route} shadows global option {min(overlap)}")
    elif not callable(fn):
        raise ValueError(f"{binding.source} must export {binding.phase}")
    try:
        if binding.phase == "command":
            params = {p.name: None for p in fn.params if p.expose_value}
            inspect.signature(fn.callback).bind(None, **params)
        elif binding.phase == "after":
            inspect.signature(fn).bind(None, None)
        else:
            inspect.signature(fn).bind(None)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"invalid signature for {binding.source}:{binding.phase}"
        ) from exc
    return fn


def _home(checkout):
    path = location(checkout).parent / "aos-extensions"
    if path.is_symlink() or (
        path.exists()
        and (
            not path.is_dir()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077
        )
    ):
        raise ValueError("extensions need a private Git common directory")
    return path


def _selection(home):
    path = home / "active"
    if path.is_symlink():
        raise ValueError("invalid extension pointer")
    return path.read_bytes() if path.exists() else None


def _describe(value):
    # Click may supply a lazy default. Do not evaluate it or hash its address.
    if callable(value):
        return {"factory": value.__module__ + "." + value.__qualname__}
    return str(value)


def _candidate(root, bundled, *, validate=True, remaining=None):
    config, packages, files = manifest.read(root, validate=validate)
    commands, hooks = plugin_bindings(packages)
    # New commands need the full collision check. Hooks on known scoped
    # leaves already have every target contract needed for the digest.
    if remaining is not None and (commands or hooks.keys() - bundled.keys()):
        bundled = dict(remaining()) | bundled
    providers(commands, hooks, bundled, config.replace)
    for name, (_, contents) in packages.items():
        files.update(
            {f"plugins/{name}/{path}": data for path, data in contents.items()}
        )
    hashes = {k: sha256(v).hexdigest() for k, v in files.items()}
    owners = {
        path: [b.provider for b in bindings] for path, bindings in commands.items()
    }
    target = {
        name: (
            getattr(bundled[name], "aos_provider", "bundled"),
            json.dumps(contract(bundled[name]), sort_keys=True, default=_describe),
        )
        for name in set(commands) | set(hooks)
        if name in bundled
    }
    scripts = sorted(
        path
        for path in files
        if path.startswith("plugins/") and (root / path).stat().st_mode & 0o100
    )
    digest = sha256(encode((1, hashes, owners, target, scripts))).hexdigest()
    info = {
        "digest": digest,
        "plugins": list(packages),
        "commands": owners,
        "hooks": {
            path: [f"{b.provider}:{b.phase}" for b in bindings]
            for path, bindings in hooks.items()
        },
        "replace": config.replace,
        "scripts": scripts,
    }
    return info, files, commands, hooks


def check(checkout, bundled):
    """Inspect tracked source without executing it or touching a live fleet."""
    home = _home(checkout)
    pointer = _selection(home)
    info, *_ = _candidate(Path(checkout) / layout.directory(checkout), bundled)
    try:
        active = _unpack(pointer)["digest"] if pointer is not None else ""
    except ValueError:
        active = "damaged"
    return dict(info, active=active)


def _unpack(raw):
    try:
        pointer = json.loads(raw)
        checksum = pointer.pop("checksum")
        if sha256(encode(pointer)).hexdigest() == checksum and re.fullmatch(
            "[0-9a-f]{32}", pointer["snapshot"]
        ):
            return pointer
    except (KeyError, TypeError, AttributeError, ValueError):
        pass
    raise ValueError("damaged extension index, run aos setup check")


def _packages(root, files, names):
    packages = {}
    for name in names:
        prefix = f"plugins/{name}/"
        hashes = {
            path.removeprefix(prefix): sha256(data).hexdigest()
            for path, data in files.items()
            if path.startswith(prefix)
        }
        packages[name] = Package(root / prefix, hashes)
    return packages


def _prepare(packages, commands, hooks, bundled):
    metadata = {}
    for path, bindings in [*commands.items(), *hooks.items()]:
        expected = (
            contract(bundled[path]) if path in bundled and path in commands else None
        )
        for binding in bindings:
            fn = _handler(packages[binding.provider], binding)
            if binding.phase == "command":
                actual = contract(fn)
                if expected is not None and expected != actual:
                    raise ValueError(f"incompatible replacement at {path}")
                expected = actual
            write, dry_run = (
                getattr(fn, "aos_write", True),
                getattr(fn, "aos_dry_run", False),
            )
            if type(write) is not bool or type(dry_run) is not bool:
                raise ValueError("invalid write or dry_run declaration")
            if binding.phase != "command" and write:
                owner_writes = (
                    metadata[_key(commands[path][0])][0]
                    if path in commands
                    else getattr(bundled[path], "aos_write", True)
                )
                if not owner_writes:
                    raise ValueError(f"write hook on read-only command: {path}")
            fields, formatted = (), ""
            if binding.phase == "command":
                fields = tuple(p.name for p in fn.params if p.expose_value)
                with click.Context(
                    fn,
                    info_name="aos " + path.replace(".", " "),
                    help_option_names=["-h", "--help"],
                    terminal_width=80,
                ) as ctx:
                    formatted = fn.get_help(ctx)
            metadata[_key(binding)] = (
                write,
                dry_run,
                getattr(fn, "help", None) or "",
                formatted,
                fields,
            )
    return metadata


def _key(binding):
    return f"{binding.route}:{binding.provider}:{binding.phase}:{binding.source}"


def _sync(directory):
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _save(path, raw, executable=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(raw)
        os.fchmod(handle.fileno(), 0o500 if executable else 0o400)
        handle.flush()
        os.fsync(handle.fileno())


def activate(checkout, bundled, digest, *, operator):
    """Prepare the approved snapshot privately. Only the final pointer is mutable."""
    home = _home(checkout)
    if not operator or os.environ.get("AOS_SEAT") or os.environ.get("AOS_EXECUTION"):
        raise ValueError("extension activation requires an unbound operator")
    if Path(checkout).resolve() != primary(home.parent):
        raise ValueError("activate in the primary checkout")
    previous = _selection(home)
    source = Path(checkout) / layout.directory(checkout)
    info, files, commands, hooks = _candidate(source, bundled)
    if digest != info["digest"]:
        raise ValueError("stale extension approval, run aos setup check")
    home.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=home) as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir(mode=0o700)
        for relative, data in files.items():
            _save(stage / relative, data, relative in info["scripts"])
        packages = _packages(stage, files, info["plugins"])
        metadata = _prepare(packages, commands, hooks, bundled)
        if _candidate(stage, bundled)[0] != info:
            raise ValueError("extension changed during preparation")
        name = uuid4().hex
        index = {"digest": digest, "snapshot": name, "metadata": metadata}
        raw = encode({**index, "checksum": sha256(encode(index)).hexdigest()})
        _save(Path(tmp) / "active", raw)
        for directory, _, _ in os.walk(stage, topdown=False):
            _sync(directory)
        with (home / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if previous != _selection(home) or info != _candidate(source, bundled)[0]:
                raise ValueError("stale extension approval, run aos setup check")
            stage.rename(home / name)
            _sync(home)
            (Path(tmp) / "active").replace(home / "active")
            _sync(home)
    return dict(info, active=digest)


def load(checkout, bundled, *, remaining=None):
    """Read the pointer once. Never consult source files in a PR worktree."""
    home = _home(checkout)
    raw = _selection(home)
    if raw is None:
        return Selection("", {}, {})
    pointer = _unpack(raw)
    root = home / manifest.relative(pointer["snapshot"])
    if not root.is_dir() or root.is_symlink():
        raise ValueError("approved extension copy missing, run aos setup activate")
    info, files, commands, hooks = _candidate(
        root, bundled, validate=False, remaining=remaining
    )
    if info["digest"] != pointer["digest"]:
        raise ValueError("approved extension copy changed, run aos setup check")
    packages = _packages(root, files, info["plugins"])

    def entry(binding):
        write, dry_run, help_text, formatted, fields = pointer["metadata"][
            _key(binding)
        ]
        return Entry(
            **vars(binding),
            package=packages[binding.provider],
            write=write,
            dry_run=dry_run,
            help=help_text,
            formatted_help=formatted,
            fields=tuple(fields),
        )

    return Selection(
        info["digest"],
        {r: entry(bs[0]) for r, bs in commands.items()},
        {r: tuple(entry(b) for b in bs) for r, bs in hooks.items()},
    )

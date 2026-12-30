"""Static registrations. No entry-point discovery or candidate code."""

import json
import os
from pathlib import Path
from collections import defaultdict
from functools import cached_property

from .catalog import CATALOG
lazy from .processes import workers


in_hook = False


class Registry:
    def __init__(self, roles=()):
        self.roles = roles
        self.readings = {}
        self.checkout = None
        self.default_board = "main"
        self.sections = defaultdict(dict)
        self.commands = {}
        self.places = {}
        self.files = {}
        self.local = {}
        self.contexts = {}
        self.parsers = {}
        self.descriptions = {}
        self.renderers = {}
        self.owners = {}
        self.destinations = {}
        self.routing = None
        self.hints = {}
        self.followers = {}
        self.hooks = defaultdict(list)
        self.providers = {}

    @cached_property
    def hook_context(self):
        return workers

    def add(self, plugin):
        self.owner = plugin.id
        plugin.register(self)

    def command_path(self, words):
        return max(
            (name for name in self.parsers if words[:len(name.split())] == name.split()),
            key=len, default=None,
        )

    def command(
        self,
        path,
        mode,
        handler,
        *,
        place=None, files=None, group=False,
        description=None,
        destination=None,
        parse=None,
        render=None,
    ):
        noun = path.split()[0]
        if path in self.commands:
            raise ValueError(f"{path}: {self.commands[path][0]} and {self.owner}")
        if mode not in ("read", "write", "wait") or path != " ".join(path.split()):
            raise ValueError("Invalid command")
        if (self.owner, path) not in (("test-broker", "pr tests publish"), ("telemetry", "seat trace")):
            if (
                self.owners.setdefault(noun, self.owner) != self.owner
                or self.owner == "test-broker"
            ):
                raise ValueError("Unowned verb")
        for existing, (_, _, _, parent) in self.commands.items():
            if (path.startswith(existing + " ") and not parent) or (
                existing.startswith(path + " ") and not group
            ):
                raise ValueError("Ambiguous command prefix")
        if description:
            self.descriptions[path] = description
        if parse:
            self.parsers[path] = parse
        if render:
            self.renderers[path] = render
        if destination:
            self.destinations[path] = destination
        self.places[path], self.files[path] = place, files
        self.commands[path] = (self.owner, mode, handler, group)

    def section(self, kind, name, handler):
        if name in self.sections[kind]:
            raise ValueError("Duplicate report section")
        self.sections[kind][name] = handler

    def routing_policy(self, policy):
        if self.routing is not None:
            raise ValueError("Duplicate routing policy")
        self.routing = policy

    def follow(self, path, fn):
        if self.owner != "test-broker" or path not in (
            "pr create", "pr ready", "pr approve", "pr request-changes"
        ):
            raise ValueError("Unowned follow-up")
        if path in self.followers:
            raise ValueError("Duplicate follow-up")
        self.followers[path] = fn

    def hook(self, path, phase, fn):
        if phase not in ("before", "after"):
            raise ValueError("Invalid phase")
        self.hooks[path, phase].append(fn)

    def select(self, slot, provider):
        if provider not in CATALOG.get(slot, {}) or slot in self.providers:
            raise ValueError("Duplicate or unsupported provider")
        self.providers[slot] = provider

    def advice(self, call, result=None):
        warnings = []
        for fn in self.hooks[call.path, "before" if result is None else "after"]:
            warnings.extend(isolate(fn, call, result, self.hook_context))
        return warnings


def _advise(channel, fn, call, result):
    global in_hook
    in_hook = True
    with channel, open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
        advice = fn(call, result)
        if isinstance(advice, tuple) and all(isinstance(s, str) for s in advice):
            packet = json.dumps(advice).encode()
            if len(packet) <= 4096:
                channel.send_bytes(packet)


def isolate(fn, call, result, ctx, timeout=0.1):
    read, write = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_advise, args=(write, fn, call, result))
    with read, write:
        try:
            child.start()
            write.close()
            if not read.poll(timeout):
                return ["hook timed out"]
            return json.loads(read.recv_bytes(4096))
        except (EOFError, OSError, ValueError, AttributeError):
            return ["hook failed"]
        finally:
            if child.pid:
                if child.is_alive():
                    child.kill()
                child.join()
                child.close()


def build(layers, root, plugins=None):
    if plugins is None:
        from aos.plugins import installed

        plugins = installed()
    registry = Registry(
        set(layers["runtime"].get("roles", {}))
        | set(layers["project"].get("routing", {}).values())
    )
    for role, settings in layers["runtime"].get("roles", {}).items():
        if reads := settings.get("reads"):
            source = layers["sources"].get(f"runtime.roles.{role}.reads", "runtime.jsonc")
            registry.readings[role] = reads, Path(source).name
    registry.roles.discard("*")
    settings = layers["runtime"].get("roles", {})
    if any(r.keys() & {"startup", "references", "format"} for r in settings.values()):
        registry.readings["*"] = settings, layers["sources"], layers["runtime"]
    registry.default_board = layers["project"].get("board", "main")
    if source := layers.get("sources", {}).get("project.id"):
        registry.checkout = Path(source).parents[2]
    for plugin in plugins:
        registry.add(plugin)
    if registry.routing:
        registry.routing.configure(layers["project"], layers.get("machine", {}), layers["runtime"])
    for slot, name in layers.providers.slots.items():
        registry.select(slot, name)
    if not layers["runtime"]["hooks"]:
        registry.hooks.clear()
    return registry

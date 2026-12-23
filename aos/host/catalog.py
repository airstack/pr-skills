from importlib import import_module
import os
from collections import UserDict
from types import MappingProxyType

from aos import GITHUB_TIMING
from aos.integrations import REGISTRATIONS
lazy from aos.adapters.harness import Harness, LocalThreads
lazy from aos.adapters.fake import Fake
lazy from aos.adapters.github import Github


def registrations(entries):
    sections, commands, threads, detect, private_env = {}, {}, {}, {}, set()
    for entry in entries:
        for field, dest in (("RUNTIME_SECTIONS", sections), ("EARLY_COMMANDS", commands), ("THREADS", threads)):
            values = getattr(entry, field, {})
            if duplicate := dest.keys() & values.keys():
                raise ValueError(f"Duplicate registration in {entry.__name__}.{field}: {sorted(duplicate)}")
            dest.update(values)
        markers = getattr(entry, "DETECT", {})
        if not markers.keys() <= getattr(entry, "THREADS", {}).keys():
            raise ValueError(f"Unknown thread provider in {entry.__name__}.DETECT")
        detect.update(markers)
        private_env.update(markers.values())
        private_env.update(getattr(entry, "PRIVATE_ENV", ()))
    return sections, commands, threads, detect, frozenset(private_env)


DOCTOR = "doctor"
DOCUMENT_READ = "read"
UNLOGGED = {
    "git": "native passthrough",
    "gh": "native passthrough",
    "setup": "runs before project settings exist",
    "project init": "runs before project settings exist",
    "project restore": "restores settings",
    DOCTOR: "must run on broken settings",
    "events export": "the collector must not log itself",
    "--version": "top-level version",
}
LOCAL_HARNESSES = {"local", "claude", "codex", "fake"}
RUNTIME_SECTIONS, EARLY_COMMANDS, THREADS, DETECT, PRIVATE_ENV = registrations(
    map(import_module, REGISTRATIONS)
)


def session_model():
    """Ask the plugin that knows session models. An empty string means unknown."""
    for entry in map(import_module, REGISTRATIONS):
        if target := getattr(entry, "SESSION_MODEL", ""):
            module, function = target.split(":")
            return getattr(import_module(module), function)()
    return ""


def thread_provider(provider, settings, transport=None):
    if provider not in THREADS:
        matches = [name for name, marker in DETECT.items() if os.environ.get(marker)]
        if not matches:
            return provider, LocalThreads()
        if len(matches) > 1:
            raise ValueError("Multiple thread providers detected. Set adapters.harness explicitly.")
        provider = matches[0]
    module, factory = THREADS[provider].split(":")
    return provider, getattr(import_module(module), factory)(settings, transport)


# Keep the catalog static. Resolve only the selected adapter classes.
# Only validated slot IDs cross process boundaries.
CATALOG = {
    "forge": {
        "github": lambda *args, **kwargs: Github(*args, **kwargs),
        "fake-github": lambda *args, **kwargs: Fake(*args, **kwargs),
        "gitlab": lambda *args, **kwargs: Fake(*args, **kwargs),
    },
    "chat": {"slack": lambda *args, **kwargs: Fake(*args, **kwargs)},
    "tracker": {"github-issues": lambda *args, **kwargs: Github(*args, **kwargs)},
    "harness": {
        name: lambda *args, **kwargs: Harness(*args, **kwargs)
        for name in LOCAL_HARNESSES | THREADS.keys()
    },
}


def readonly(value):
    if isinstance(value, dict):
        return MappingProxyType({k: readonly(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(map(readonly, value))
    return value


TIMING = {"github": GITHUB_TIMING, "github-issues": GITHUB_TIMING}
HOSTS = {"github": "github.com", "github-issues": "github.com"}


class Providers(UserDict):
    """Validate slots at resolution, construct each selected adapter on first use."""

    def __init__(self, root, slots, layers=None):
        self.layers = layers or {}
        self.root = root
        self.slots = {"harness": "local"} | slots
        self.by_name = {}
        for slot, name in self.slots.items():
            if name not in CATALOG.get(slot, {}):
                raise ValueError(f"adapters.{slot}: Unsupported provider slot")
            if name in self.by_name:
                raise ValueError(f"adapters.{slot}: Provider name used in two slots: {name}")
            self.by_name[name] = slot
        super().__init__(dict.fromkeys(self.by_name))

    def __getitem__(self, name):
        if self.data[name] is None:
            slot = self.by_name[name]
            self.data[name] = CATALOG[slot][name](self.root, name, slot, settings=readonly(self.layers))
        return self.data[name]

    def constructed(self):
        """Iterating UserDict.values() would construct every selected adapter."""
        return (adapter for adapter in self.data.values() if adapter is not None)

    def host(self, name):
        return HOSTS.get(name, "local")

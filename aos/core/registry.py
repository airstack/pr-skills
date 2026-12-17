"""Select bundled code by ID. No dynamic module lookup or executable config."""

from hashlib import blake2b
from pathlib import Path
from typing import Literal

import msgspec

from .api import Name, Wire, encode

# Bump this for incompatible state semantics not expressible in the operation
# schemas. Runtime package hashes identify builds, not the writer contract.
WRITER_CONTRACT = "aos.1"


class Config(Wire):
    aos: Literal[1]
    slots: dict[Name, Name]
    services: dict[Name, Name]


def digest(value):
    return blake2b(encode(value), digest_size=16).hexdigest()


class Registry:
    def __init__(self, config, available):
        self.config = config
        self.plugins = {}
        self.operations = {}
        self.hooks = []
        self.decoders = {}
        for slot, provider in sorted(config.slots.items()):
            matches = [
                p
                for p in available
                if p.id == provider and p.slot == slot and p.api == 1
            ]
            if len(matches) != 1:
                raise ValueError("unknown or ambiguous slot provider")
            plugin = self.plugins[slot] = matches[0]
            for op in plugin.operations:
                if op.name in self.operations or op.name.split(".")[0] != slot:
                    raise ValueError("duplicate or misplaced operation")
                self.operations[op.name] = op
                self.decoders[op.name] = msgspec.json.Decoder(op.params)
            for hook in plugin.hooks:
                if hook.mode == "project" and (
                    not hook.prefix.startswith(slot + "/")
                    or not hook.prefix.endswith("/")
                ):
                    raise ValueError("projector needs an owned namespace")
            self.hooks.extend(plugin.hooks)
        if len({h.name for h in self.hooks}) != len(self.hooks):
            raise ValueError("duplicate hook")
        events = {op.event for op in self.operations.values()}
        for hook in self.hooks:
            if hook.mode not in ("check", "required", "project") or not any(
                hook.matches(event) for event in events
            ):
                raise ValueError("invalid or unbound hook")
        remaining = set(self.plugins)
        loaded = set()
        while remaining:
            ready = {s for s in remaining if set(self.plugins[s].requires) <= loaded}
            if not ready:
                raise ValueError("missing or cyclic dependency")
            remaining -= ready
            loaded.update(ready)
        services = [(name, p.id) for p in self.plugins.values() for name in p.services]
        if len(services) != len(config.services) or dict(services) != config.services:
            raise ValueError("service binding mismatch")
        artifact = Path(__file__).resolve().parents[1] / "runtime.sha256"
        # The installed writer label also appears in migration artifacts.
        # Its format is independent of future state-contract changes.
        self.writer = "aos.1"
        if artifact.exists():
            checksum = artifact.read_text().strip()
            if len(checksum) != 64 or any(
                c not in "0123456789abcdef" for c in checksum
            ):
                raise ValueError("invalid runtime digest")
            self.writer += "-" + checksum
        # Keep diagnostics and migration fencing bound to the exact installed
        # bytes. Only the contract participates in shared-state admission.
        self.pin = digest({**self.describe(), "writer": WRITER_CONTRACT})

    def describe(self):
        return {
            "config": msgspec.to_builtins(self.config),
            "writer": self.writer,
            "operations": {
                name: {
                    "v": op.v,
                    "roles": list(op.roles),
                    "event": op.event,
                    "kind": op.kind,
                    "repair": op.repair,
                    "internal": op.internal,
                    "replay": op.replay,
                    "payload": msgspec.json.schema(op.params),
                    "result": msgspec.json.schema(op.result),
                }
                for name, op in self.operations.items()
            },
            "hooks": [
                {"name": h.name, "mode": h.mode, "match": h.match, "prefix": h.prefix}
                for h in self.hooks
            ],
        }

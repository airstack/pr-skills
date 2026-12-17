"""The SDK never hands a hook a mutable reference to the parsed inputs."""

from collections.abc import Mapping
from types import MappingProxyType

import click

from ..api import Refused


class Fields(Mapping):
    def __init__(self, fields, edit=None):
        object.__setattr__(
            self, "_fields", MappingProxyType({k: freeze(v) for k, v in fields.items()})
        )
        object.__setattr__(self, "_edit", edit)

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __getitem__(self, key):
        return self._fields[key]

    def __setitem__(self, key, value):
        if not self._edit:
            raise Refused("immutable_input")
        self._edit(key, value)
        object.__setattr__(
            self, "_fields", MappingProxyType({**self._fields, key: freeze(value)})
        )

    __setattr__ = __setitem__

    def __iter__(self):
        return iter(self._fields)

    def __len__(self):
        return len(self._fields)


def freeze(value):
    if isinstance(value, Mapping):
        return Fields(value)
    if isinstance(value, (list, tuple)):
        return tuple(map(freeze, value))
    return value


def plain(value):
    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def child_params(ctx, fields):
    """Validate typed values without turning them into shell text or parsing argv."""
    params = {p.name: p for p in ctx.command.params if p.expose_value}
    if set(fields) - params.keys():
        raise Refused("unknown_child_argument")
    for name, p in params.items():
        source = (
            click.core.ParameterSource.COMMANDLINE
            if name in fields
            else click.core.ParameterSource.DEFAULT
        )
        ctx.set_parameter_source(name, source)
        raw = fields[name] if name in fields else p.get_default(ctx)
        if raw is None and p.required:
            raise Refused("missing_child_argument")
        ctx.params[name] = p.process_value(ctx, raw)

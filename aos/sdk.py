"""Public Python surface for trusted repository extensions."""

from contextlib import closing, contextmanager
from pathlib import Path

import click
from click import argument, option

from .bundle import registry
from .core.engine import Authority
from .core.identity import OPERATOR
from .core.invocation import current
from .core.store import Store
from .plugins import decode

__all__ = [
    "after_hook",
    "argument",
    "before_hook",
    "click",
    "command",
    "connect",
    "current",
    "option",
]


def _declare(component, write, dry_run):
    if type(write) is not bool or type(dry_run) is not bool:
        raise TypeError("write and dry_run must be boolean")
    component.aos_write = write
    component.aos_dry_run = dry_run
    return component


def before_hook(*, write=True, dry_run=False):
    """Declare whether this hook can write and whether it handles preview."""
    return lambda fn: _declare(fn, write, dry_run)


after_hook = before_hook


def command(*, write=True, dry_run=False, editable=(), **kwargs):
    """Export one Click leaf. The first parameter receives the invocation context."""

    def decorate(fn):
        from functools import wraps

        @wraps(fn)
        def invoke(**values):
            return fn(current(), **values)

        invoke.__click_params__ = list(getattr(fn, "__click_params__", ()))
        cmd = click.command(**kwargs)(invoke)
        cmd.aos_editable = frozenset(editable)
        return _declare(cmd, write, dry_run)

    return decorate


@contextmanager
def connect(directory: Path, caller=OPERATOR, *, history=False, config=None):
    path = directory / "plugins.json"
    if config is None and path.exists():
        config = path.read_bytes()
    selected = registry(config)
    with closing(Store(directory, decode, history)) as store:
        yield Authority(store, selected, caller)

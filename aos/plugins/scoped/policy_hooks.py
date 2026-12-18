"""Run approved repository review policy hooks under a finite time budget.

Hooks come only from the operator-approved extension snapshot. Each evaluation
runs in a forked child that is killed at its deadline. The child receives
immutable facts and a read-only forge view. Output is validated by the caller.
"""

import json
import os
import select
import signal
import time
import warnings
from types import MappingProxyType

import click

from aos.core.api import Refused
from aos.observe import trace

from .runtime import action

REQUIREMENTS = "policy.requirements"
CARRY = "policy.carry"
LIMIT = 65536
READS = (
    "repository",
    "issue",
    "pull",
    "comments",
    "reviews",
    "paths",
    "diff",
    "closing_links",
)


def _target(obj, params):
    raise Refused("scoped.policy_hook_target")


def _placeholder(path):
    @action(path, write=False)
    def target():
        """Review policy hook target. Inspect policy with aos pr status."""
        raise click.UsageError("Policy hook target. Inspect with aos pr status.")

    target.hidden = True
    target.aos_validate = _target
    return target


# Register these with the scoped actions so plugins can name them as hook targets.
TARGETS = (_placeholder(REQUIREMENTS), _placeholder(CARRY))


class ReadOnlyForge:
    """Expose only forge reads to repository policy."""

    def __init__(self, api):
        object.__setattr__(self, "_api", api)

    def __getattr__(self, name):
        if name not in READS:
            raise AttributeError(f"policy hooks cannot use forge.{name}")
        return getattr(self._api, name)

    def __setattr__(self, name, value):
        raise AttributeError("read-only forge")


class PolicyContext:
    """The only argument besides the built-in proposal."""

    def __init__(self, route, facts, api):
        self.route = route
        self.facts = _freeze(facts)
        self.forge = ReadOnlyForge(api)


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


def selection():
    """The snapshot selected for this invocation, or None outside the scoped CLI."""
    ctx = click.get_current_context(silent=True)
    return ctx.find_root().meta.get("selection") if ctx else None


def hooks(route, chosen=None):
    chosen = selection() if chosen is None else chosen
    if not chosen:
        return ()
    return tuple(h for h in chosen.hooks.get(route, ()) if h.phase == "after")


def digest(chosen=None):
    chosen = selection() if chosen is None else chosen
    return getattr(chosen, "digest", "") or ""


def _child(entry, route, facts, proposal, api, writer):
    code = 1
    try:
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        fn = entry.load()
        if getattr(fn, "aos_write", True):
            raise ValueError("policy hooks must declare write=False")
        answer = fn(PolicyContext(route, facts, api), _freeze(proposal))
        data = json.dumps({"result": answer}).encode()
        if len(data) <= LIMIT:
            os.write(writer, data)
            code = 0
    except BaseException:  # noqa: BLE001 - any failure is reported as unknown
        code = 1
    finally:
        os._exit(code)


def run(entry, route, facts, proposal, api, *, timeout):
    """Return (result, None) or (None, failure). Never raise for hook faults."""

    def _done(result, failure):
        trace.event("policy.hook.exec", provider=entry.provider, result=failure or "ok")
        return result, failure

    reader, writer = os.pipe()
    try:
        with warnings.catch_warnings():
            # The child only runs the hook and exits. It never returns to the caller.
            warnings.simplefilter("ignore", DeprecationWarning)
            pid = os.fork()
    except OSError:
        os.close(reader)
        os.close(writer)
        return _done(None, "unavailable")
    if pid == 0:  # pragma: no cover - exercised in the child process
        os.close(reader)
        _child(entry, route, facts, proposal, api, writer)
    os.close(writer)
    chunks, size, failure = [], 0, None
    deadline = time.monotonic() + timeout
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                failure = "timeout"
                break
            ready, _, _ = select.select([reader], [], [], left)
            if not ready:
                failure = "timeout"
                break
            chunk = os.read(reader, 8192)
            if not chunk:
                break
            size += len(chunk)
            if size > LIMIT:
                failure = "oversized"
                break
            chunks.append(chunk)
    finally:
        os.close(reader)
        if failure:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        _, status = os.waitpid(pid, 0)
    if failure:
        return _done(None, failure)
    if not os.WIFEXITED(status) or os.WEXITSTATUS(status):
        return _done(None, "failed")
    try:
        return _done(json.loads(b"".join(chunks))["result"], None)
    except (ValueError, KeyError, TypeError):
        return _done(None, "invalid")

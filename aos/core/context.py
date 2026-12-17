"""Shared CLI workspace and response handling."""

import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

import click
import msgspec

from .api import Caller, Refused
from .engine import Authority
from .identity import OPERATOR
from .store import Store


def machine_output(route):
    """These routes feed other programs even without explicit JSON flags."""
    return route.startswith("api.") or route in {"machine.hooks", "hook.observe"}


def emit(value):
    from .invocation import active

    ctx = click.get_current_context(silent=True)
    params = ctx.find_root().params if ctx else {}
    route = getattr(ctx.command, "aos_path", "") if ctx else ""
    payload = msgspec.json.encode(value)
    if params.get("raw_json", True) or active.get() or machine_output(route):
        click.echo(payload.decode())
    else:
        from .output import render

        click.echo(render(route, msgspec.json.decode(payload)))


@dataclass(frozen=True)
class Workspace:
    root: Path
    decode: Callable
    history: bool = False

    registry: Callable | None = None
    caller: Caller = OPERATOR
    managed: bool = False
    repository: str | None = None
    node: str | None = None
    lookup: Callable | None = None
    observer: bool = False

    def verify_repository(self, repo):
        if self.managed and (
            repo.lower() != self.repository or self.lookup(repo) != self.node
        ):
            raise Refused("fleet.repository_mismatch")

    @property
    def receiver(self):
        return None if self.caller == OPERATOR else self.caller

    @contextmanager
    def authority(self, *, readonly=False):
        if self.observer and not readonly:
            raise Refused("fleet.read_only")
        if not readonly:
            self.root.parent.mkdir(exist_ok=True, mode=0o700)
        config = self.root / "plugins.json"
        selected = self.registry(config.read_bytes() if config.exists() else None)
        with closing(
            Store(self.root, self.decode, self.history, readonly=readonly)
        ) as store:
            if self.managed and not store.production:
                raise Refused("fleet.unenrolled")
            yield Authority(store, selected, self.caller)

    @contextmanager
    def session(self):
        if self.observer:
            raise Refused("fleet.read_only")
        try:
            self.root.parent.mkdir(mode=0o700, exist_ok=True)
            with closing(Store(self.root, self.decode, self.history)) as store:
                if self.managed:
                    if not store.production:
                        raise Refused("fleet.unenrolled")
                    config = self.root / "plugins.json"
                    store.writer_pin = self.registry(
                        config.read_bytes() if config.exists() else None
                    ).pin
                result = {}
                yield store, result
                emit(
                    {
                        **result,
                        "pending": store.counts(),
                        "history_drops": store.history.dropped,
                    }
                )
        except (sqlite3.Error, OSError) as exc:
            raise click.ClickException(str(exc)) from exc


def deliver(result):
    emit(result)
    if result.exit_code:
        raise click.exceptions.Exit(result.exit_code)


def argument(text):
    """Accept one JSON value or stdin, bounded before decoding."""
    raw = click.get_binary_stream("stdin").read(65537) if text == "-" else text.encode()
    if len(raw) > 65536:
        raise click.BadParameter("maximum input size is 64 KiB")
    try:
        return msgspec.json.decode(raw)
    except msgspec.DecodeError as exc:
        raise click.BadParameter("expected JSON") from exc

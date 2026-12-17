"""Release SQLite and plugin memory before entering a long background wait."""

import os

import click

from aos.core.context import deliver, emit
from aos.core.tracing import arming
from aos.core.watcher import client
from aos.core.watcher.arming import arm
from aos.core.watcher.config import Settings, settings


def run(
    workspace,
    scope,
    timeout,
    *,
    background,
    unified=None,
    batch=None,
    low_batch=None,
    fallback=None,
    fallback_after=None,
):
    if not scope and not workspace.receiver:
        raise click.UsageError("provide a scope or bind a seat with --as")
    with workspace.authority() as authority:
        if not background:
            result = authority.call(
                "watch.wait", {"scope": scope, "timeout_ms": int(timeout * 1000)}
            )
            if result.exit_code:
                deliver(result)
            emit(result.data)
            return
        store = authority.store
        cfg = (
            settings(store.directory) if store.production else Settings(normal=0, low=0)
        )
        explicit = (
            click.get_current_context().get_parameter_source("timeout")
            == click.core.ParameterSource.COMMANDLINE
        )
        if not explicit:
            timeout = cfg.timeout
        plan = arm(
            store,
            workspace.receiver,
            scope,
            timeout,
            unified=unified,
            explicit=explicit,
        )
        options = {
            "unified": bool(unified),
            "normal": cfg.normal if batch is None else batch,
            "low": cfg.low if low_batch is None else low_batch,
            "fallback_after": (fallback_after or cfg.fallback_after)
            if (cfg.fallback if fallback is None else fallback)
            else 0,
        }
        if plan.immediate is not None:
            emit(
                dict(
                    plan.immediate,
                    pending=store.counts(),
                    history_drops=store.history.dropped,
                )
            )
            return
    args = (workspace.root, plan.scope, plan.timeout, plan.caller)
    if workspace.managed:
        click.echo(
            f"Experimental watch armed for up to {plan.timeout:g}s. On timeout check "
            "the inbox, board and PRs. Run aos service watcher status for diagnostics "
            "or aos watch mode manual to opt out.",
            err=True,
        )
    arming(workspace)
    root = click.get_current_context().find_root()
    opts = root.params
    # Keep the shared reset lock across exec so a reconnect cannot start
    # another watcher after the operator has replaced the fleet.
    if workspace.managed:
        os.set_inheritable(root.meta["fleet_lock_fd"], True)
    return client.background_wait(
        *args,
        options=options,
        text=not (opts.get("json_output") or opts.get("raw_json")),
    )

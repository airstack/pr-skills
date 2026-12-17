"""Release SQLite and plugin memory before entering a long background wait."""

import os

import click

from aos.core.context import deliver, emit
from aos.core.tracing import arming
from aos.core.watcher import client
from aos.core.watcher.arming import arm


def run(workspace, scope, timeout, *, background):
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
        plan = arm(store, workspace.receiver, scope, timeout)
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
            "or aos watch-mode manual to opt out.",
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
        *args, text=not (opts.get("json_output") or opts.get("raw_json"))
    )

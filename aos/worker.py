"""Assemble the watcher sources once per enrolled workspace."""

import os
import sys
from pathlib import Path

from .core.watcher.server import run
from .plugins import decode
from .plugins.inbox import watch_page


def sources(root, generation):
    from .core.local_config import diagnostics
    from .core.watcher.config import settings
    from .core.watcher.sources import Sources
    from .plugins.board.github import GitHub
    from .plugins.board.recovery import recover
    from .plugins.board.repository import lookup
    from .plugins.retention import maintenance
    from .plugins.scheduler.github import synchronize
    from .sdk import connect

    history = diagnostics(root)

    def fenced(fn):
        def invoke():
            with connect(root, history=history) as authority:
                authority.service_generation = generation
                return fn(authority)

        return invoke

    def refresh(authority):
        repo = authority.store.repository
        if lookup(repo) != authority.store.node:
            raise ValueError("repository mismatch")
        return synchronize(authority, GitHub(repo))

    def reconcile(authority):
        pending = authority.provider_call("board.outstanding", {})
        if pending.exit_code or not pending.data["entries"]:
            return pending
        repo = authority.store.repository
        if lookup(repo) != authority.store.node:
            raise ValueError("repository mismatch")
        return recover(authority, GitHub(repo), pending)

    # A one-call override must not shorten an enabled service's lifetime.
    if settings(root).enabled:
        os.environ.pop("AOS_TEMPORARY_WATCH", None)
    elif not os.getenv("AOS_TEMPORARY_WATCH"):
        raise ValueError("watcher disabled")
    with connect(root) as authority:
        claim = authority.provider_call("watch.start", {"generation": generation})
        if claim.exit_code:
            raise ValueError(claim.code)

    def release():
        with connect(root) as authority:
            authority.provider_call("watch.stop", {"generation": generation})

    return Sources(
        {
            "supervision": (
                5,
                fenced(lambda a: a.provider_call("supervision.tick", {})),
            ),
            "landing": (5, fenced(lambda a: a.provider_call("landing.remind", {}))),
            "decisions": (5, fenced(lambda a: a.provider_call("decision.expire", {}))),
            "retention": (60, fenced(maintenance.callback())),
            "pulls": (60, fenced(refresh)),
            "board": (30, fenced(reconcile)),
        }
    ), release


if __name__ == "__main__":
    run(
        Path(sys.argv[1]),
        decode,
        int(sys.argv[2]) if len(sys.argv) > 2 else None,
        sources,
        watch_page,
    )

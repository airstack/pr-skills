"""Run only in a fresh, capped mount supplied by bwrap, never against host storage."""

import json
import os
import shutil
from pathlib import Path
from contextlib import closing

from aos.host import projects
from aos.core import location, store, sync
from aos.host import sync as delivery
from aos.sdk import Destination

MOUNT = Path("/mnt")


def fill(root, leave=0):
    free = shutil.disk_usage(root).free
    # A retried transaction can run the injector again on an already full mount.
    if free == leave:
        return
    with (root / "fill").open("ab") as file:
        os.posix_fallocate(file.fileno(), file.tell(), free - leave)
    assert shutil.disk_usage(root).free == leave


def run():
    if (
        location.mounts().get(MOUNT) != "tmpfs"
        or shutil.disk_usage(MOUNT).total != 300 << 20
        or any(MOUNT.iterdir())
    ):
        raise RuntimeError("Requires private 300 MiB tmpfs")
    root = MOUNT / "project"
    store.create(root, "p7")
    providers = projects.resolve(
        pinned={
            "directory": str(root),
            "project": {"adapters": {"forge": "fake-github"}},
        }
    ).providers
    dest = Destination("fake-github", "account", "pr:0", "pr.comment")
    with closing(store.Store(root, "p7")) as state:
        from aos.plugins.inbox import Policy

        state.routing = Policy()

        def send(handler=None):
            return delivery.send(
                state, providers, dest, body=b"private", launch=False, handler=handler
            )

        fill(root, 4096 * 4)

        def exhaust(tx):
            # The injector fills after publication so the SQLite transaction gets ENOSPC.
            fill(root)

        try:
            send(exhaust)
            raise AssertionError("Intent committed")
        except store.Failure as error:
            first = error.code
            assert error.details["unsaved"] == b"private"
        assert first == "STATE_FULL", first
        assert not providers["fake-github"].path.exists()
        assert state.db.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
        (root / "fill").unlink()
        original = delivery.Sender.push

        def accept_then_fill(sender, *args):
            result = original(sender, *args)
            assert result.status == "confirmed"
            fill(root)
            return result

        delivery.Sender.push = accept_then_fill
        receipt = send()
        (root / "fill").unlink()
        attempt = sync.latest(state.db, receipt["operation"])
        assert attempt.status == "started"
        assert state.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert providers["fake-github"].inspect(attempt).status == "confirmed"
        return dict(
            intent=first,
            remote=receipt["status"],
            persisted=attempt.status,
            reserve=(root / "state/reserve").stat().st_blocks * 512,
        )


if __name__ == "__main__":
    from benchmarks import check_space

    check_space()
    print(json.dumps(run()))

"""Machine record access, shared with the hub readers after integration."""

from contextlib import contextmanager
import fcntl

from aos.host.projects import save
from . import read


@contextmanager
def locked(root):
    with (root / "records.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def machines(root):
    return [read(path) for path in (root / "machines").glob("*.json")]


def machine(root, key):
    return next((m for m in machines(root) if key in (m["id"], m["name"])), None)


def put(root, record):
    save(root / "machines" / (record["id"] + ".json"), record)


def server(root, process, started):
    save(root / "server.json", dict(v=1, process=process, started=started))

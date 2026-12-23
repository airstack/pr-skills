import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from contextlib import closing

from aos.core.store import Store, Failure
from aos.host.sync import send
from aos.host import projects
from aos.observe.store import record
from aos.observe.reader import status
from aos.sdk import Destination
from .run import clock, stats


def full(root):
    root_dir = str(Path(__file__).resolve().parents[2])
    args = [
        "bwrap",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        root_dir,
        root_dir,
        "--chdir",
        root_dir,
        "--size",
        str(300 << 20),
        "--tmpfs",
        "/mnt",
        "--",
        sys.executable,
        "-B",
        "-m",
        "benchmarks.contention.full",
    ]
    return json.loads(subprocess.check_output(args, text=True))


def busy(root):
    worker = subprocess.Popen(
        [
            sys.executable,
            "-c",
            """
import os,signal,sys
from pathlib import Path
from aos.core.store import Store
store=Store(Path(sys.argv[1]),"p7")
store.db.execute("BEGIN IMMEDIATE")
os.kill(os.getpid(),signal.SIGSTOP)
store.close()
""",
            str(root),
        ]
    )
    pid = worker.pid
    os.waitpid(pid, os.WUNTRACED)
    with closing(Store(root, "p7")) as store:
        start = clock()
        starts = []
        store.timing = lambda first, *rest: starts.append(first)
        try:
            send(
                store,
                projects.resolve(
                    pinned={
                        "directory": str(root),
                        "project": {"adapters": {"forge": "fake-github"}},
                    }
                ).providers,
                Destination("fake-github", "account", "pr:0", "pr.comment"),
                body=b"unsaved",
            )
            raise AssertionError("escaped")
        except Failure as error:
            returned = clock()
            elapsed = returned - starts[0]
            assert error.details["unsaved"] == b"unsaved"
            result = dict(
                code=error.code,
                exit=error.exit_code,
                wait_ms=1000 * error.details["elapsed"],
                return_ms=1000 * elapsed,
                total_ms=1000 * (returned - start),
                retries=error.details["retries"],
            )
        finally:
            os.kill(pid, signal.SIGCONT)
            worker.wait(timeout=5)
        assert not (root / "fake.sqlite").exists()
        store.write(lambda tx: tx.db.execute("UPDATE seats SET counter=1 WHERE id='0'"))
        return result


def pinned(root):
    hold = []

    def timing(first, acquired, prepared, committed, retries, outcome):
        if acquired is not None:
            hold.append((prepared or committed) - acquired)

    with (
        closing(Store(root, "p7")) as reader,
        closing(Store(root, "p7", timing=timing)) as store,
    ):
        store.checkpoint(limit=0)
        with reader.read() as db:
            db.execute("SELECT * FROM project").fetchone()
            for i in range(10000):
                store.write(
                    lambda tx: tx.db.execute(
                        "UPDATE seats SET counter=counter+1 WHERE id='0'"
                    )
                )
            pinned = store.checkpoint()
        final = store.checkpoint(limit=0)
        assert (
            store.db.execute("SELECT counter FROM seats WHERE id='0'").fetchone()[0]
            == 10000
        )
        return dict(hold=stats(hold), pinned=pinned, final=final)


def quota(root):
    class Quota:
        def offer(self, batch):
            record(root, batch, 1024)

    with closing(Store(root, "p7", Quota())) as store:
        store.write(lambda tx: tx.event("assignment.claimed", "a"))
        return status(store)


FAULTS = dict(full=full, busy=busy, pinned=pinned, quota=quota)

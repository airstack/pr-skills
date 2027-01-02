"""A wait checks one due job per turn and never joins a worker."""

import aos
import json
import os
import fcntl
import stat
import subprocess
import sys
import time
from collections import deque
from contextlib import closing
from pathlib import Path

from aos import release_fds
from .registry import build
from .catalog import RUNTIME_SECTIONS
lazy from aos.adapters.harness import worker_environment
lazy from aos.core import claims, waits, retention, polling, router, sync as state_sync
lazy from aos.core import fallback
from aos.core.store import Store, Failure, uid
from aos.observe.store import Writer
lazy from . import poll, projects, sync, actions, reach
lazy from .wait import wait


def run(spec):
    started = time.monotonic()
    layers = projects.resolve(pinned=spec)
    layers["duty_started"] = started
    root = Path(layers["directory"])
    project = layers["project"]["id"]
    with (
        closing(Writer(root, layers["cap"])) as history,
        closing(Store(root, project, history)) as store,
    ):
        store.routing = build(layers, root).routing
        store.machine_id = layers["machine_id"]
        if list(store.identity) != layers["identity"]:
            return
        try:
            work(store, layers, project)
        finally:
            if store.wake_targets:
                reach.deliver(store, layers, sender=())


# For all seats that one command left for later.
WAKES_SECONDS = 300


def wake_seats(store, layers, seats):
    """Try each seat once, one after another, each with its own time limit."""
    end = time.monotonic() + WAKES_SECONDS
    for seat in seats:
        if time.monotonic() >= end:
            return
        store.wake_targets.add(seat)
        store.wake_deadline = None
        try:
            reach.deliver(store, layers, sender=())
        except Failure as exc:
            # A busy database must not keep out the other seats.
            if exc.code not in ("STATE_BUSY", "BUDGET"):
                raise
        store.wake_targets.clear()


# Longer than all attempts to shrink the log, with time for slow disks.
CHECKPOINT_LEASE = 30


def checkpoint_due(store, seconds):
    """Only a checkpoint job writes or touches the main file, so its age is the shared schedule."""
    try:
        return (Path(str(store.path) + "-wal").stat().st_size > 0
                and not 0 <= time.time() - store.path.stat().st_mtime < seconds)
    except FileNotFoundError:
        return False


def checkpoint(store, project, seconds, reserved=None):
    if not checkpoint_due(store, seconds):
        return
    lease = store.write(lambda tx: claims.acquire(tx, "checkpoint", project, claims.identity(), CHECKPOINT_LEASE, reserved))
    if not lease:
        return
    try:
        # Another worker can finish between the first check and the lease.
        if checkpoint_due(store, seconds):
            store.checkpoint()
            # A reader can block all progress. The next attempt still waits its turn.
            os.utime(store.path)
    finally:
        try:
            store.write(lambda tx: lease.renew(tx.db, 0))
        except Failure as exc:
            # An expired lease is already free. The rest of the turn must still run.
            if exc.code != "FENCED":
                raise


def work(store, layers, project):
    key = layers["key"]
    duration = layers["lease"]
    reserved = layers.get("reserved")
    if key == "wakes":
        wake_seats(store, layers, layers["seats"])
        return
    if key == "threads":
        reach.refresh(store, layers.providers[layers.providers.slots["harness"]],
                      layers["machine"]["listener_grace"], force=layers["force"], started_at=layers.get("duty_started"))
        return
    if key == "fallback":
        from aos.integrations.t3 import fallback as carrier

        fallback.run(store, layers["alias"], carrier, store.root.parents[1] / "t3", 
                     layers["runtime"].get("t3", {}).get("mcp", "auto"), reserved)
        return
    if key == "sweep":
        # A sweep comes first in a turn. Rare writes without a wait would never reach the checkpoint.
        checkpoint(store, project, layers["machine"]["checkpoint_seconds"])
        retention.sweep(store, layers["machine"])
        memory = layers["runtime"].get("memory", {})
        if memory.get("enabled"):
            from aos.memory.workspaces import sweep
            sweep(store.root, store.db, store.machine_id, memory["retention_days"], store=store)
        return
    if key is None:
        checkpoint(store, project, layers["machine"]["checkpoint_seconds"], reserved)
        return
    adapter = layers.providers[layers["provider"]]
    if layers.get("inspection"):
        actions.recover(
            store,
            adapter,
            layers["inspection"],
            state_sync.Policy(**layers["timing"]),
            reserved,
        )
        return
    if layers.get("batch"):
        poll.batch(store, key, adapter, duration, layers["interval"], reserved)
        return
    if store.db.execute("SELECT 1 FROM feeds WHERE id=?", (key,)).fetchone():
        poll.scan(store, key, adapter, duration, layers["interval"], reserved)
        return
    token = poll.claim(store, key, duration, reserved)
    if token:
        page = adapter.pull(key, token[1])
        poll.apply(
            store,
            *token,
            page["items"],
            complete=page["complete"],
            interval=layers["interval"],
        )


# How often the waits of a project look for work in all seats, threads and feeds.
SCAN_SECONDS = 5


def own_file(found):
    """Something else can change the time of any other file, and so stop or repeat the scans."""
    return stat.S_ISREG(found.st_mode) and found.st_nlink == 1 and found.st_uid == os.geteuid()


# A worker takes its lease only after its imports. Until then the reservation keeps the job from
# the other waits. It covers a slow start and ends long before a normal lease if the worker dies.
RESERVE_SECONDS = 15
# The reservation is optional work in a wait. It must not hold up mail while the database is busy.
RESERVE_WAIT = 0.25


class Duties:
    def __init__(self, host, sources=(), *, slots=2):
        self.host = host
        self.sources = dict(sources)
        self.queue = deque(self.sources)
        self.checkpoint_at = 0
        self.scan_at = 0
        self.slots = slots
        self.active = {}
        self.batch = None
        self.helper = None
        self.prefer_inspection = True
        self.reserved = {}

    def reap(self):
        """Forget finished workers. Return whether there was one."""
        finished = False
        for key, (child, end) in list(self.active.items()):
            if child.poll() is not None:
                del self.active[key]
                finished = True
                if self.batch == key:
                    self.batch = None
            elif time.monotonic() >= end:
                child.kill()
        return finished

    def tick(self):
        """One turn of a wait. The scans read many rows, so all waits share one schedule for them.

        The schedule is the time of a file and has no owner. If the wait that took a turn dies, any
        other wait takes the next one. A scan that finds work opens the schedule again.
        """
        # A finished worker can leave more work, for example the next page of a source.
        scan = self.reap() or self.scan_due()
        shared = scan and self.schedule_scan(None)
        # A command has one budget for its wakes. A wait can run for an hour, so each turn has its own.
        self.host.store.wake_deadline = None
        more = self.turn(scan=scan, reap=False)
        if not scan:
            return
        if more:
            self.schedule_scan((0, 0))
        # A wait without a free slot leaves the open schedule to the others until a worker ends.
        # Without a usable file, each wait keeps its own schedule.
        rest = not shared or len(self.active) >= self.slots
        self.scan_at = time.monotonic() + SCAN_SECONDS if rest else 0

    @property
    def scan_path(self):
        return self.host.store.root / "state/duty.scan"

    def scan_due(self):
        if time.monotonic() < self.scan_at:
            return False
        try:
            found = self.scan_path.lstat()
        except OSError:
            return True
        return not own_file(found) or not 0 <= time.time() - found.st_mtime < SCAN_SECONDS

    def schedule_scan(self, times):
        """Set the file time. Return whether the file is usable. A wait must never block here."""
        try:
            handle = os.open(self.scan_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError:
            return False
        try:
            if not own_file(os.fstat(handle)):
                return False
            os.utime(handle, times)
            return True
        except OSError:
            return False
        finally:
            os.close(handle)

    def threads_due(self, *, force=False):
        host = self.host
        harness = host.providers[host.providers.slots["harness"]]
        return reach.due(host.store.db, harness, host.layers["machine"]["listener_grace"], host.store.machine_id,
                         force=force)

    def checkpoint_due(self):
        seconds = self.host.layers["machine"].get("checkpoint_seconds")
        return (seconds is not None and time.monotonic() >= self.checkpoint_at
                and checkpoint_due(self.host.store, seconds))

    def reserve(self, job, kind, key):
        """Take the lease of a job for the worker that starts next.

        Return True if this wait got it, False if another one has it and None if the database is busy.
        After None, stop the turn: the next job would wait for the same database.
        """
        token = "reserved:" + uid()
        seconds = min(RESERVE_SECONDS, self.host.policy.lease)
        try:
            lease = self.host.store.write(lambda tx: claims.acquire(tx, kind, key, token, seconds),
                                          deadline=time.monotonic() + RESERVE_WAIT)
        except Failure as exc:
            # A wait must survive a busy database. The job stays due.
            if exc.code not in ("STATE_BUSY", "BUDGET", "STORAGE", "STATE_FULL"):
                raise
            return None
        if lease:
            self.reserved[job] = token
        return bool(lease)

    def turn(self, *, foreground=False, scan=True, reap=True):
        """Do the due work. Return whether a scan can find more work at once."""
        if reap:
            self.reap()
        more = False
        host = self.host
        if not self.helper or self.helper.poll() is not None:
            self.helper = sync.ensure(host.store, host.providers, host.policy)
        grace = host.layers["machine"].get("listener_grace")
        # One check of the machine directory for each scan.
        serving = bool(scan and grace) and claims.serving(host.store.machine_id)
        if grace:
            try:
                if scan:
                    changes = host.store.db.total_changes
                    waits.duties(host.store, grace, foreground=foreground, serving=serving)
                    more = host.store.db.total_changes != changes
                else:
                    # Each turn sends one page of a board notice. Recipients must not wait for a scan.
                    router.deliver_directives(host.store)
                if host.store.wake_targets:
                    reach.deliver(host.store, host.layers)
            except Failure as exc:
                # The command already committed. Retry optional duties next turn.
                if exc.code not in ("STATE_BUSY", "BUDGET", "STORAGE", "STATE_FULL"):
                    raise
        if len(self.active) >= self.slots:
            return True
        inspection = None
        due_action = host.store.db.execute(
            """SELECT a.id,a.provider FROM actions a JOIN attempts t ON a.id=t.operation
            WHERE t.status IN ('started','uncertain') AND a.inspect_due<=? AND NOT EXISTS
             (SELECT 1 FROM leases WHERE kind='inspect' AND key=a.id AND boot=? AND until>?)
            ORDER BY a.inspect_due LIMIT 1""",
            (time.time(), claims.BOOT, time.monotonic()),
        ).fetchone()
        machine = host.layers["machine"]
        if (
            "sweep_seconds" in machine
            and "sweep" not in self.active
            and retention.due(host.store.db, machine, time.time())
        ):
            key = "sweep"
        elif (
            due_action
            and self.prefer_inspection
            and due_action[1] in host.providers
            and due_action[0] not in self.active
        ):
            self.prefer_inspection = False
            key = inspection = due_action[0]
            self.sources[key] = due_action[1]
            if not self.reserve(key, "inspect", key):
                return more
        elif None not in self.active and self.checkpoint_due():
            key = None
            # A worker that dies leaves the file old. Do not start one each turn.
            reserved = self.reserve(key, "checkpoint", host.store.project)
            self.checkpoint_at = time.monotonic() + (
                host.layers["machine"]["checkpoint_seconds"] if reserved else SCAN_SECONDS
            )
            if not reserved:
                return more
        elif serving and "fallback" not in self.active and fallback.due(host.store):
            key = "fallback"
            if not self.reserve(key, "carry", host.store.project):
                return more
        elif scan and grace and "threads" not in self.active and self.threads_due():
            key = "threads"
        elif self.queue:
            self.prefer_inspection = True
            key = self.queue[0]
            self.queue.rotate(-1)
            if (
                key in self.active
                or not host.store.db.execute(
                    f"""SELECT 1 FROM sources s LEFT JOIN feeds f ON f.id=s.id
                    WHERE s.id=? AND s.due<=? AND NOT coalesce({polling.IDLE},0)
                    AND NOT (? AND coalesce(json_extract(f.spec,'$.host'),'')='github.com')""",
                    (key, time.time(), bool(polling.limited(host.store.root))),
                ).fetchone()
                or not self.reserve(key, "poll", key)
            ):
                return more
        else:
            self.prefer_inspection = True
            if not scan:
                return
            due = host.store.db.execute(
                f"""SELECT s.id,f.spec,{polling.BATCHABLE} FROM feeds f JOIN sources s ON s.id=f.id
                WHERE s.due<=? AND NOT EXISTS (SELECT 1 FROM leases WHERE kind='poll'
                AND key=s.id AND boot=? AND until>?) AND NOT {polling.IDLE}
                AND NOT (? AND json_extract(f.spec,'$.host')='github.com')
                ORDER BY s.due LIMIT 8""",
                (time.time(), claims.BOOT, time.monotonic(),
                 bool(polling.limited(host.store.root))),
            ).fetchall()  # An open cursor would keep the old view and block the reservation.
            busy = self.batch is not None and self.batch in self.active
            for key, source, batch in due:
                batch = batch and machine["poll_seconds"] < 300
                if batch and (busy or host.store.db.execute(
                    "SELECT 1 FROM leases WHERE kind='batch' AND boot=? AND until>?",
                    (claims.BOOT, time.monotonic()),
                ).fetchone()):
                    busy = True
                    continue
                provider = json.loads(source)["provider"]
                if key not in self.active and provider in host.providers:
                    # Another wait can take the job after this scan. Then try the next one.
                    reserved = self.reserve(key, *(("batch", host.store.project) if batch else ("poll", key)))
                    if reserved is None:
                        return more
                    if not reserved:
                        busy = busy or batch
                        continue
                    if batch:
                        self.batch = key
                    elif key == self.batch:
                        self.batch = None
                    self.sources[key] = provider
                    break
            else:
                return more
        self.launch(key, inspection)
        return True

    def wake(self, seats):
        """Start one job that wakes these seats. Return whether it runs."""
        self.launch("wakes", seats=seats)
        return "wakes" in self.active

    def launch(self, key, inspection=None, *, force=False, seats=()):
        host = self.host
        machine = host.layers["machine"]
        spec = dict(
            directory=str(host.store.root),
            identity=host.store.identity,
            machine=host.layers["machine"],
            machine_id=host.store.machine_id,
            alias=host.layers.get("alias", ""),
            project=dict(
                id=host.store.project,
                **{
                    k: v
                    for k, v in host.layers.get("project", {}).items()
                    if k in ("routing", "board", "boards", "labels")
                },
                adapters={p.slot: p.id for p in host.providers.values()},
            ),
            key=key,
            provider=self.sources.get(key),
            cap=host.writer.cap,
            lease=host.policy.lease,
            interval=host.layers["machine"]["poll_seconds"],
            runtime={
                "hooks": False,
                **{k: v for k, v in host.layers.get("runtime", {}).items()
                   if k in ("wake", "wake_verify_seconds", "memory") or k in RUNTIME_SECTIONS},
            },
            batch=key is not None and key == self.batch,
            inspection=inspection,
            reserved=self.reserved.pop(key, None),
            timing=vars(host.policy),
        )
        if aos.trace and aos.trace.level == "trace":
            spec["trace"] = aos.trace.context()
        if key == "threads":
            spec["force"] = force
        if key == "wakes":
            spec["seats"] = list(seats)
        guard = None
        try:
            if key in ("sweep", "threads"):
                guard = os.open(
                    host.store.root / ("state/duty.start" if key == "sweep" else "state/threads.start"),
                    os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                    0o600,
                )
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if key == "threads" and not self.threads_due(force=force):
                    return
                if key == "sweep" and not retention.due(host.store.db, machine, time.time()):
                    return
            child = subprocess.Popen(
                [sys.executable, "-m", "aos.host.duties", json.dumps(spec)],
                cwd=Path(__file__).resolve().parents[2],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=worker_environment(),
                pass_fds=release_fds() + (() if guard is None else (guard,)),
            )
        except OSError:
            return
        finally:
            if guard is not None:
                os.close(guard)
        budget = host.policy.lease
        if key == "sweep":
            budget = 300
        elif key == "threads":
            budget = reach.BATCH_SECONDS + 1
        elif key == "fallback":
            budget = fallback.BATCH_SECONDS + 1
        elif key == "wakes":
            budget = WAKES_SECONDS
        elif key is None:
            budget = max(budget, CHECKPOINT_LEASE)
        # An inspection or poll may commit a notice before waking its recipient.
        if "wake_verify_seconds" in spec["runtime"]:
            budget += 5 + spec["runtime"]["wake_verify_seconds"]
        self.active[key] = (child, time.monotonic() + budget)

    def listen(self, seat, seen, deadline, **options):
        return wait(
            self.host.store,
            seat,
            seen,
            deadline,
            self.tick,
            self.host.layers["machine"]["counter_ms"] / 1000,
            **options,
        )


if __name__ == "__main__":
    spec = json.loads(sys.argv[1])
    if context := spec.pop("trace", None):
        from aos.observe.log import worker
        key = spec["key"]
        kind = {None: "checkpoint", "threads": "threads", "fallback": "fallback", "sweep": "sweep", "wakes": "wakes"}.get(
            key, "inspect" if spec["inspection"] else "poll"
        )
        worker(context, "duty." + kind, run, spec)
    else:
        run(spec)

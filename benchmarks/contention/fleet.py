"""Open-loop arrivals. Worker pipes return timings only after the invocation."""

from collections import Counter
from contextlib import closing, contextmanager
from multiprocessing.connection import wait
import os
import signal
import sqlite3
import time

from aos.core import claims, sync
from aos.core.store import Store, Failure
from aos.host import poll
from aos.host import sync as delivery
from aos.host.cli import Host
from aos.observe import reader
from aos.sdk import Destination

from .run import (
    DURATION,
    WARMUP,
    SAMPLE,
    arm,
    clock,
    collect,
    launch,
    receive,
    sleep_until,
    stats,
)

MIX = ("send", "ack", "claim", "poll")
STEADY = ("snapshot",) * 4 + ("send", "send", "ack", "claim")


def perform(host, index, kind, number, seed):
    topic = f"pr:{0 if number % 2 == 0 else 1 + (number // 2 + seed) % 32}"
    if kind == "poll":
        token = poll.claim(host.store, str(index), 2)
        if not token:
            raise Failure("NO_LEASE")
        page = [
            dict(
                provider="fake-github",
                host="local",
                resource=topic,
                object=f"comment:{number}:{j}",
                version="1",
            )
            for j in range(16)
        ]
        poll.apply(host.store, *token, page)
        return
    args = ()
    options = {}
    seat = str(index)
    if kind == "send":
        # Seats 0 and 1 listen on every topic. A sender never routes to itself.
        if index < 2:
            seat = f"writer-{index}"
        args = (Destination("fake-github", "account", topic, "pr.comment"),)
        options = dict(topic=topic, body=b"X" * 1024)
    if kind == "ack":
        seat = "0"
        args = (f"ack{number}", 1)
    if kind == "claim":
        args = (f"claim{number}",)
    result, warnings = host.invoke("fixture " + kind, args, seat=seat, **options)
    if kind == "send":
        return result["operation"]


def agent(layers, index, seed, pipe):
    spans = []

    def timing(*span):
        spans.append(span)

    with closing(Host(layers, timing)) as host:
        pipe.send(True)
        while job := pipe.recv():
            at, kind, number = job
            sleep_until(at)
            spans.clear()
            error = None
            op = None
            started = clock()
            try:
                op = perform(host, index, kind, number, seed)
            except Failure as exc:
                error = (
                    exc.code,
                    exc.details.get("elapsed", 0),
                    exc.details.get("retries", 0),
                )
            except Exception as exc:
                error = (repr(exc), 0, 0)
            pipe.send((at, kind, clock(), started, spans, error, op))
    # Only the measuring harness joins for post-trial inventory, never a command.
    if hasattr(host.writer, "worker"):
        host.writer.worker.wait(timeout=15)
    pipe.send(host.writer.dropped)


def stopped(root, kind, pipe):
    with closing(Store(root, "p7")) as store:
        if kind == "poll":
            assert poll.claim(store, "64", 2)
        else:
            assert store.write(
                lambda tx: claims.acquire(tx, "sync", "p7", claims.identity(), 2)
            )
        expiry = store.db.execute(
            "SELECT until FROM leases WHERE kind=?", (kind,)
        ).fetchone()[0]
        pipe.send(expiry)
        os.kill(os.getpid(), signal.SIGSTOP)


@contextmanager
def freeze(host, enabled):
    workers = []
    evidence = {}
    try:
        if enabled:
            for kind in ("sync", "poll"):
                pair = launch(stopped, host.store.root, kind)
                workers.append(pair)
                evidence[kind] = receive(pair)
                # The fork server owns waitpid. The worker already holds its lease.
            fake = host.providers["fake-github"]
            fake.control.write_text("down")
            receipt = delivery.send(
                host.store,
                host.providers,
                Destination("fake-github", "a", "pr:0", "pr.comment"),
                launch=False,
                body=b"Z" * 1024,
            )
            fake.control.unlink()
            # Give the writer its initialization packet, then stop it with a second batch pending.
            host.writer.worker.send_signal(signal.SIGSTOP)
            os.waitpid(host.writer.worker.pid, os.WUNTRACED)
            host.store.write(
                lambda tx: tx.event("assignment.claimed", "frozen-history")
            )
            evidence["operation"] = receipt["operation"]
        yield evidence
    finally:
        for p, pipe in workers:
            p.kill()
            p.join()
        if enabled and hasattr(host.writer, "worker"):
            host.writer.worker.send_signal(signal.SIGCONT)
            host.writer.close()
            host.writer.worker.wait(timeout=15)


def recover(host, evidence):
    store = host.store
    # Replacement submits from another host, independent of the frozen writer.
    poll_done = sync_done = None
    start = clock()
    helper = None
    while clock() < start + 6 and (not poll_done or not sync_done):
        if not poll_done and clock() >= evidence["poll"]:
            token = poll.claim(store, "64", 2)
            if token:
                poll.apply(store, *token, [])
                poll_done = clock() - evidence["poll"]
        if not helper and clock() >= evidence["sync"]:
            helper = delivery.ensure(store, host.providers, host.policy)
        if (
            not sync_done
            and sync.latest(store.db, evidence["operation"]).status == "confirmed"
        ):
            sync_done = clock() - evidence["sync"]
        time.sleep(0.025)
    if helper:
        helper.wait(timeout=5)
    return dict(poll=poll_done, sync=sync_done)


def steady(workers, start):
    # Absolute deadlines preserve offered load even when an earlier command is late.
    pending = Counter()
    rows = []
    peak = 0
    pipes = [pipe for p, pipe in workers]
    counts = Counter()

    def gather(timeout):
        for pipe in wait([p for p in pipes if pending[p]], timeout):
            rows.append(pipe.recv())
            pending[pipe] -= 1

    for i in range(DURATION * 32):
        arrival = start + i / 32
        while clock() < arrival:
            gather(max(0, arrival - clock()))
        for kind in [STEADY[i % 8], "poll"] if i % 16 == 0 else [STEADY[i % 8]]:
            pipe = pipes[(i + i // 64 + (1 if kind == "poll" else 0)) % 64]
            pipe.send((arrival, kind, counts[kind]))
            pending[pipe] += 1
            counts[kind] += 1
            peak = max(peak, sum(pending.values()))
    while sum(pending.values()):
        gather(1)
        if clock() > start + DURATION + 30:
            raise TimeoutError("undrained")
    return [r for r in rows if r[0] >= start + WARMUP], peak


def bursts(workers, size):
    rows = []
    for round_no in range(100):
        arrival = clock() + 0.01
        for i, (_, pipe) in enumerate(workers[:size]):
            index = round_no * size + i
            kind = MIX[(index + round_no * (size != 1)) % 4]
            pipe.send((arrival, kind, index // 4))
        for pair in workers[:size]:
            rows.append(receive(pair))
    return rows, size


def metrics(rows, wakes, peak, seconds):
    all_spans = [span for row in rows for span in row[4]]
    waits = [(a if a is not None else c) - f for f, a, b, c, r, outcome in all_spans]
    poll_holds = []
    errors = Counter()
    retries = sum(s[4] for s in all_spans)
    commits = []
    latency = []
    for at, kind, done, started, spans, error, op in rows:
        if error:
            errors[error[0]] += 1

        successful = [span for span in spans if span[-1] == "committed"]
        if successful and (kind != "poll" or (not error and len(successful) == 2)):
            if kind == "poll":
                poll_holds.append(successful[-1][2] - successful[-1][1])
            commit = successful[-1 if kind == "poll" else 0][3]
            latency.append(commit - at)
            if kind == "send":
                commits.append(commit)
    # Seat 1 receives every send. Poll and ack changes have their own counters.
    detections = [detected for value, detected, turn in wakes[1][1]]
    import bisect

    wake = []
    for commit in commits:
        i = bisect.bisect_left(detections, commit)
        if i < len(detections):
            wake.append(detections[i] - commit)
    last = max(row[2] for row in rows)
    first = min(row[0] for row in rows)
    completed = len(rows) - sum(errors.values())
    return dict(
        offered=dict(Counter(row[1] for row in rows)),
        completed=completed,
        calls_s=round(completed / max(last - first, seconds), 3),
        peak_outstanding=peak,
        drain=max(0, last - first - seconds)
        if seconds
        else last - max(row[0] for row in rows),
        errors=dict(errors),
        busy_retries=retries,
        wait=stats(waits),
        hold=stats(
            [(b or c) - a for f, a, b, c, r, outcome in all_spans if a is not None]
        ),
        outcomes=dict(Counter(span[-1] for span in all_spans)),
        poll_hold=stats(poll_holds),
        sync_ms=stats([c - b for f, a, b, c, r, outcome in all_spans if b is not None]),
        commit=stats(latency),
        wake=stats(wake),
        undetected=len(commits) - len(wake),
        harness=stats([t for n, changes in wakes for v, d, t in changes]),
        arrival_lag=stats([r[3] - r[0] for r in rows]),
    )


def inventory(store, rows):
    root = store.root
    db = store.db
    health = reader.status(store)
    files = set(row[0] for row in db.execute("SELECT name FROM files"))
    actual = set(str(p.relative_to(root)) for p in (root / "messages/bodies").iterdir())
    with closing(sqlite3.connect(root / "fake.sqlite")) as remote:
        posts = [row[0] for row in remote.execute("SELECT operation FROM posts")]
    confirmed = set(
        r[0] for r in db.execute("SELECT id FROM outbox WHERE status='confirmed'")
    )
    refs = set(r[0] for r in db.execute("SELECT id FROM outbox"))
    returned = set(r[6] for r in rows if r[6])
    overdue = db.execute(
        f"SELECT min(due) FROM outbox WHERE {sync.PENDING}"
    ).fetchone()[0]
    return dict(
        integrity=db.execute("PRAGMA integrity_check").fetchone()[0],
        fk_errors=len(db.execute("PRAGMA foreign_key_check").fetchall()),
        backlog=len(refs - confirmed),
        stuck=db.execute(
            "SELECT count(*) FROM outbox WHERE stop IS NOT NULL"
        ).fetchone()[0],
        overdue=max(0, time.time() - (overdue or time.time())),
        duplicate_posts=len(posts) - len(set(posts)),
        remote_mismatch=len(confirmed.symmetric_difference(posts)),
        unknown_ids=len(returned - refs),
        missing_files=len(files - actual),
        orphans=len(actual - files),
        bad_routes=db.execute("""SELECT count(*) FROM messages m WHERE number>0 AND
            (SELECT count(*) FROM obligations o WHERE o.subject=m.id)!=2""").fetchone()[
            0
        ],
        history_losses=health["losses"],
        gaps=sum(b - a + 1 for a, b in health["gaps"]),
        wal_peak=store.checkpoint()["bytes"],
        disk=sum(p.stat().st_blocks * 512 for p in root.rglob("*") if p.is_file()),
    )


def exercise(name, root, layers, seed):
    size = int(name.split("-")[-1]) if "burst" in name else 0
    workers = []
    waits = []
    with closing(Host(layers)) as host:
        try:
            waits = arm(layers, seed)
            workers = [launch(agent, layers, i, seed) for i in range(size or 64)]
            for pair in workers:
                receive(pair)
            with freeze(host, "stalled" in name) as evidence:
                recovery = recover(host, evidence) if evidence else {}
                start = clock() + 0.25
                for _, pipe in waits:
                    pipe.send(
                        (
                            start,
                            start + (720 if size else DURATION + 60),
                            start,
                            start + (720 if size else DURATION + 60),
                        )
                    )
                if size:
                    sleep_until(start)
                    rows, peak = bursts(workers, size)
                else:
                    rows, peak = steady(workers, start)
                for _, pipe in workers:
                    pipe.send(None)
                overflow = sum(collect(workers))
                time.sleep(0.5)
                for _, pipe in waits:
                    pipe.send(None)
                wakes = collect(waits)
                result = metrics(rows, wakes, peak, 0 if size else SAMPLE)
                result.update(recovery=recovery, overflow=overflow)
            time.sleep(0.5)
            result.update(inventory(host.store, rows))
            return result
        finally:
            for process, pipe in workers + waits:
                if process.is_alive():
                    process.kill()
                process.join()

"""A one-shot sender and one leased, independently restartable project helper."""

import aos
from dataclasses import replace
lazy import hashlib
import fcntl
import json
import os
lazy from .processes import workers
import sqlite3
lazy import socket
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from aos import release_fds
from aos.host import projects
lazy from aos.core import claims, content, router, sync, mail
from aos.core.store import Failure, Store, uid
from aos.observe.store import Writer
from aos.sdk import Attempt, Outcome


def _dispatch(conn, adapter, context=None):
    with conn:
        if context:
            from aos.observe.log import Invocation
            aos.trace = Invocation(context, time.monotonic(), context["command"], "sender")
        raw = conn.makefile("rb").readline()
        if not raw:
            return
        data = json.loads(raw)
        attempt = Attempt(**data["attempt"])
        remaining = attempt.until - time.monotonic()
        if not sync.expired(attempt) and remaining >= adapter.minimum:
            if json.loads(attempt.intent).get("type") == "action":
                result = adapter.execute(attempt, remaining)
            else:
                result = adapter.push(
                    attempt, bytes.fromhex(data["payload"]), remaining
                )
        else:
            result = Outcome("absent", "deadline")
        reply = vars(result).copy()
        if context:
            reply["steps"] = aos.trace.steps
        conn.sendall(json.dumps(reply).encode())


class Sender:
    """Prepare a clean one-shot process before committing its identity."""

    def __init__(self, adapter):
        self.channel, child = socket.socketpair()
        with child:
            context = aos.trace.context() if aos.trace else None
            self.worker = workers.Process(target=_dispatch, args=(child, adapter, context))
            try:
                self.worker.start()
            except Exception:
                self.channel.close()
                raise
        self.identity = claims.identity(self.worker.pid)

    def close(self):
        self.channel.close()
        if self.worker.is_alive():
            self.worker.kill()
        self.worker.join()
        self.worker.close()

    def push(self, attempt, payload):
        try:
            self.channel.settimeout(max(0.001, attempt.until - time.monotonic()))
            self.channel.sendall(
                json.dumps(dict(attempt=vars(attempt), payload=payload.hex())).encode()
                + b"\n"
            )
            data = self.channel.makefile("rb").read()
            reply = json.loads(data)
            steps = reply.pop("steps", ())
            if aos.trace:
                aos.trace.extend(steps)
            return Outcome(**reply)
        except (OSError, ValueError):
            return Outcome("uncertain", "lost sender")


def eligible(providers, dest):
    adapter = providers.get(dest["provider"])
    if adapter and dest["account"] and dest["action"] in adapter.capabilities:
        return adapter


def deliver(store, attempt, sender, policy, payload, lease=None, deadline=float("inf")):
    with store.read() as db:
        sync.check_send(db, attempt, policy, lease)
    outcome = sender.push(attempt, payload)
    # An accepted external mutation needs a chance to record evidence even
    # when the intent used the entire shared acquisition budget.
    if store.remaining_wait is not None:
        store.remaining_wait = max(store.remaining_wait, 0.025)
    deadline = max(deadline, time.monotonic() + 0.025)
    return store.write(
        lambda tx: sync.record(tx, attempt, outcome, policy, lease=lease),
        deadline=deadline,
    )


def send(
    store,
    providers,
    dest,
    *,
    body=b"",
    attachments=(),
    topic="pr:1",
    actor="system",
    foreground=False,
    deadline=float("inf"),
    policy=sync.Policy(),
    expires=None,
    launch=True,
    handler=None,
    call=None,
    operator=False,
    publication_plan=None,
):
    from contextlib import ExitStack

    subject = publication_plan.subject if publication_plan else uid()
    previous = publication_plan.previous if publication_plan else 0
    adapter = eligible(providers, vars(dest)) if dest else None

    def render(data):
        return adapter.render(data, vars(dest)) if adapter else data

    rendered = b"" if foreground else render(b"".join((body, *attachments)))
    if adapter and hasattr(adapter, "validate"):
        try:
            adapter.validate(rendered)
        except ValueError as exc:
            raise Failure("USAGE", message=str(exc)) from exc
    fingerprint = hashlib.sha256(rendered).hexdigest()
    now = time.time()
    if expires is None:
        expires = now + getattr(store.routing, "open_days", 30) * 86400
    if dest and not foreground:
        expires = min(expires, now + getattr(store.routing, "sync_days", 30) * 86400)
    if foreground and not adapter:
        raise Failure("UNAVAILABLE")
    receipt = {}
    try:
        with store.command(), ExitStack() as stack:
            publication = stack.enter_context(ExitStack())
            files = (
                ()
                if foreground
                else publication.enter_context(
                    content.publish(store, subject, previous, body, attachments)
                )
            )
            try:
                payload = b"".join(
                    content.verify(store.root / f.name, f.digest, f.size) for f in files
                )
                payload = render(payload)
            except (Failure, OSError, ValueError):
                payload = None
            sender = stack.enter_context(closing(Sender(adapter))) if adapter else None

            def apply(tx):
                if not foreground and expires <= time.time():
                    raise Failure("CONFLICT", reason="expired")
                if publication_plan:
                    receipt.update(handler(tx, replace(publication_plan, files=files)))
                    if not dest:
                        return
                elif handler:
                    handler(tx)
                if foreground:
                    receipt["event"] = tx.event(
                        "merge.requested"
                        if dest.action == "merge"
                        else "issue.updated",
                        subject,
                    )["id"]
                elif not publication_plan:
                    receipt.update(
                        router.message(
                            tx, subject, 0, topic, files, mail.fixture_post(topic)
                        )
                    )
                op, intent = sync.request(
                    tx,
                    dest,
                    subject,
                    previous + 1,
                    files,
                    receipt["event"],
                    expires,
                    foreground=foreground,
                    fingerprint=fingerprint,
                )
                receipt.update(operation=op, status="queued")
                if payload is None:
                    sync.stop(tx, op, "payload unavailable")
                    receipt["status"] = "stuck"
                    return
                budget = min(policy.request, deadline - time.monotonic() - 0.05)
                if adapter and budget >= adapter.minimum:
                    receipt["status"] = "started"
                    return sync.start(
                        tx,
                        op,
                        intent,
                        sender.identity,
                        time.monotonic() + budget,
                        policy,
                        cause=receipt["event"],
                    )
                if foreground:
                    raise Failure("UNAVAILABLE")

            attempt = store.write(
                apply, actor=actor, deadline=deadline, call=call, operator=operator
            )
            publication.close()
            if attempt:
                try:
                    receipt["status"] = deliver(
                        store, attempt, sender, policy, payload, deadline=deadline
                    )
                    if receipt["status"] in ("stale", "fenced"):
                        current = sync.latest(store.db, attempt.operation)
                        receipt["status"] = (
                            current.status
                            if current.status in ("confirmed", "rejected")
                            else "uncertain"
                        )
                except (Failure, OSError, ValueError):
                    receipt["status"] = "uncertain"
    except (Failure, OSError) as error:
        if isinstance(error, OSError):
            import errno

            error = Failure("STATE_FULL" if error.errno == errno.ENOSPC else "STORAGE")
        error.details.update(subject=subject, unsaved=body, attachments=attachments)
        if error.details.get("unknown"):
            try:
                with closing(Store(store.root, store.project)) as check:
                    if check.db.execute(
                        "SELECT 1 FROM messages WHERE id=?", (subject,)
                    ).fetchone():
                        return receipt
            except Exception:
                error.details.pop("unsaved")
        raise error
    if launch and not foreground:
        ensure(store, providers, policy)
    if foreground and receipt["status"] != "confirmed":
        raise Failure(
            {"absent": "UNAVAILABLE", "rejected": "REJECTED"}.get(
                receipt["status"], "UNCERTAIN"
            ),
            **receipt,
        )
    return receipt


def ensure(store, providers, policy):
    item = sync.next_item(store.db)
    if not item:
        return
    if item["status"] == "started" and item["due"] > time.time():
        active = sync.latest(store.db, item["id"])
        if active and not sync.expired(active) and not claims.gone(active.sender):
            return
    # An expiring startup marker prevents a burst of interpreters before
    # the first one reaches SQLite. Only the database lease permits work.
    try:
        fd = os.open(
            store.root / "state/sync.start",
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(fd, "r+") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _launch(store, providers, policy, guard)
    except OSError:
        return


def _launch(store, providers, policy, guard):
    row = store.db.execute(
        "SELECT * FROM leases WHERE kind='sync' AND key=?", (store.project,)
    ).fetchone()
    if (
        row
        and row["boot"] == claims.BOOT
        and row["until"] > time.monotonic()
        and not claims.gone(row["holder"])
    ):
        return
    if not sync.next_item(store.db):
        return
    generation = row["generation"] if row else 0
    try:
        prior, expires, sender = json.loads(guard.read(512))
        if (
            prior == generation
            and expires > time.monotonic()
            and isinstance(sender, str)
            and not claims.gone(sender)
        ):
            return
    except (ValueError, TypeError):
        pass
    args = [
        sys.executable,
        "-m",
        "aos.host.sync",
        json.dumps(
            dict(
                trace=aos.trace.context() if aos.trace else None,
                directory=str(store.root),
                identity=store.identity,
                project=dict(
                    id=store.project,
                    adapters={p.slot: p.id for p in providers.values()},
                ),
                machine=vars(policy),
                history_bytes=getattr(store.history, "cap", None),
            )
        ),
    ]
    child = subprocess.Popen(
        args,
        start_new_session=True,
        pass_fds=release_fds(),
        cwd=Path(__file__).resolve().parents[2],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    guard.seek(0)
    guard.truncate(0)
    json.dump(
        (generation, time.monotonic() + policy.lease, claims.identity(child.pid)), guard
    )
    return child


def work(store, lease, row, providers, policy):
    op = row["id"]
    intent = json.loads(row["intent"])
    adapter = eligible(providers, intent)
    previous = sync.latest(store.db, op)

    def current(tx):
        lease.check(tx.db)
        observed = tx.db.execute("SELECT * FROM outbox WHERE id=?", (op,)).fetchone()
        if observed != row or sync.latest(tx.db, op) != previous:
            raise Failure("CONFLICT")

    if reason := sync.allowed(row, policy):

        def stop(tx):
            current(tx)
            sync.stop(tx, op, reason)

        store.write(stop)
    elif not adapter:

        def missing(tx):
            current(tx)
            sync.defer(
                tx,
                op,
                policy,
                "missing account" if not intent["account"] else "missing dependency",
            )

        store.write(missing)
    elif previous and previous.status in ("started", "uncertain"):
        finished = claims.gone(previous.sender)
        try:
            outcome = adapter.inspect(previous)
        except Exception:
            outcome = Outcome("uncertain", "inspection failed")
        result = store.write(
            lambda tx: sync.record(
                tx,
                previous,
                outcome,
                policy,
                inspect=True,
                finished=finished,
                lease=lease,
            )
        )
        if result == "fenced":
            raise Failure("FENCED")
    else:
        try:
            payload = b"".join(content.read(store, key) for key, _ in intent["files"])
            payload = adapter.render(payload, intent)
            if hashlib.sha256(payload).hexdigest() != intent["fingerprint"]:
                raise Failure("STORAGE")
        except (Failure, OSError, ValueError):

            def unavailable(tx):
                current(tx)
                sync.stop(tx, op, "payload unavailable")

            store.write(unavailable)
            return
        with closing(Sender(adapter)) as sender:

            def begin(tx):
                current(tx)
                return sync.start(
                    tx,
                    op,
                    row["intent"],
                    sender.identity,
                    time.monotonic() + policy.request,
                    policy,
                    lease,
                )

            attempt = store.write(begin)
            deliver(store, attempt, sender, policy, payload, lease)


def _take(store, holder, policy):
    row = store.db.execute(
        "SELECT holder FROM leases WHERE kind='sync' AND key=?", (store.project,)
    ).fetchone()
    dead = row[0] if row and claims.gone(row[0]) else None
    return store.write(
        lambda tx: claims.acquire(tx, "sync", store.project, holder, policy.lease, dead)
    )


def release_if_idle(tx, lease):
    lease.check(tx.db)
    if sync.next_item(tx.db):
        return False
    lease.renew(tx.db, 0)
    return True


def drain(store, providers, policy):
    holder = claims.identity()
    lease = None
    delay = 0.01
    while True:
        try:
            if lease is None:
                lease = _take(store, holder, policy)
                if not lease:
                    return
                renew = time.monotonic() + policy.lease / 2
            if time.monotonic() >= renew:
                store.write(lambda tx: lease.renew(tx.db, policy.lease))
                renew = time.monotonic() + policy.lease / 2
            row = sync.next_item(store.db)
            if not row:
                if store.write(lambda tx: release_if_idle(tx, lease)):
                    return
            elif row["due"] > time.time():
                time.sleep(
                    max(0, min(row["due"] - time.time(), renew - time.monotonic()))
                )
            else:
                if aos.trace and aos.trace.parent:
                    try:
                        aos.trace.measure("helper.item", work, store, lease, row, providers, policy)
                    finally:
                        aos.trace.flush(store.history)
                else:
                    work(store, lease, row, providers, policy)
            delay = 0.01
        except (Failure, sqlite3.OperationalError, OSError) as exc:
            if isinstance(exc, Failure):
                if exc.code == "CONFLICT":
                    continue
                if exc.code == "FENCED":
                    return
                if exc.code not in ("STATE_BUSY", "BUDGET", "STORAGE", "STATE_FULL"):
                    raise
            time.sleep(min(delay, policy.lease / 4))
            delay = min(delay * 2, 1)


if __name__ == "__main__":
    os.umask(0o077)
    spec = json.loads(sys.argv[1])
    context = spec.pop("trace", None)
    layers = projects.resolve(pinned=spec)
    root = Path(layers["directory"])
    with (
        closing(
            Writer(root, layers["history_bytes"])
            if layers["history_bytes"]
            else Writer(root)
        ) as history,
        closing(Store(root, layers["project"]["id"], history)) as store,
    ):
        if list(store.identity) == layers["identity"]:
            policy = sync.Policy(**layers["machine"])
            if context:
                from aos.observe.log import worker
                worker(context, "helper", drain, store, layers.providers, policy)
            else:
                drain(store, layers.providers, policy)

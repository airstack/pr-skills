"""Durable intent and compare-and-set transitions. Core never calls a provider."""

lazy import json
lazy import re
import time
from dataclasses import dataclass

lazy from aos.sdk import Attempt

lazy from . import claims
lazy from .claims import BOOT
lazy from .store import Failure, uid

MAIL = {"pr.comment", "issue.comment", "chat.post"}
PENDING = "stop IS NULL AND quarantine=0 AND status NOT IN ('confirmed','rejected')"


@dataclass(frozen=True)
class Policy:
    lease: float = 2.0
    backoff: float = 0.25
    retries: int = 6
    age: float = 3600.0
    request: float = 0.5


def sync_event(tx, op, kind, subject, rev=1, **data):
    event = tx.event(kind, subject, rev, **data)
    tx.db.execute(
        "UPDATE outbox SET event=?,event_type=?,seq=? WHERE id=?",
        (event["id"], kind, event["seq"], op),
    )


def attempt_event(tx, op, number, kind, **data):
    event = tx.event(kind, op, number, **data)
    tx.db.execute(
        "UPDATE attempts SET event=?,event_type=?,seq=? WHERE operation=? AND number=?",
        (event["id"], kind, event["seq"], op, number),
    )


def latest(db, operation):
    row = db.execute(
        """SELECT operation,number,generation,status,sender,intent,until,boot,lease,started
                        FROM attempts WHERE operation=? ORDER BY number DESC LIMIT 1""",
        (operation,),
    ).fetchone()
    return Attempt(*row) if row else None


def confirmation(db, operation):
    """The event that confirmed this operation, or None.

    The plus sign keeps SQLite off the status index, which holds every confirmed attempt.
    """
    row = db.execute(
        "SELECT event FROM attempts WHERE operation=? AND +status='confirmed'", (operation,)
    ).fetchone()
    return row and row[0]


def next_item(db):
    return db.execute(
        f"SELECT * FROM outbox WHERE {PENDING} ORDER BY due LIMIT 1"
    ).fetchone()


def request(
    tx, dest, subject, rev, files, cause, expires, *, fingerprint, foreground=False
):
    if (dest.action in MAIL) == foreground:
        raise ValueError("Only message sync may enter the backlog")
    op = uid()
    who = tx.db.execute("SELECT alias FROM seats WHERE id=?", (tx.actor,)).fetchone()
    intent = json.dumps(
        dict(
            operation=op,
            fingerprint=fingerprint,
            project=tx.project,
            seat=tx.actor,
            seat_alias=who[0] if who else None,
            subject=subject,
            rev=rev,
            files=[(f.id, f.digest) for f in files],
            **vars(dest),
        ),
        sort_keys=True,
    )
    if not foreground:
        destination = json.dumps([dest.provider, dest.account, dest.target])
        tx.db.execute(
            """INSERT INTO outbox
            (id,subject,rev,destination,kind,purpose,intent,seat,created,expires,status,due)
            VALUES(?,?,?,?,?,?,?,?,?,?,'queued',?)""",
            (
                op,
                subject,
                rev,
                destination,
                dest.action,
                dest.purpose,
                intent,
                tx.actor,
                time.time(),
                expires,
                time.time(),
            ),
        )
        tx.db.executemany(
            "INSERT INTO sync_files VALUES(?,?)", [(op, f.id) for f in files]
        )
        sync_event(tx, op, "sync.requested", subject, rev, cause=cause, operation=op)
    return op, intent


def allowed(row, policy):
    if row["expires"] <= time.time():
        return "expired"
    if row["created"] + policy.age <= time.time():
        return "age"
    if row["retries"] >= policy.retries:
        return "retry limit"


def stop(tx, op, reason):
    tx.db.execute("UPDATE outbox SET stop=? WHERE id=?", (reason, op))
    if reason != "expired":
        sync_event(tx, op, "sync.stuck", op, reason=reason)


def defer(tx, op, policy, reason):
    row = tx.db.execute("SELECT * FROM outbox WHERE id=?", (op,)).fetchone()
    due = min(
        time.time() + policy.backoff * 2 ** min(row["retries"], 6),
        row["expires"],
        row["created"] + policy.age,
    )
    tx.db.execute("UPDATE outbox SET retries=retries+1,due=? WHERE id=?", (due, op))
    if limit := allowed(
        tx.db.execute("SELECT * FROM outbox WHERE id=?", (op,)).fetchone(), policy
    ):
        stop(tx, op, limit + " " + reason if limit != "expired" else limit)


def validate(db, op, policy, lease=None):
    if lease:
        lease.check(db)
    row = db.execute("SELECT * FROM outbox WHERE id=?", (op,)).fetchone()
    if row and (row["quarantine"] or row["stop"] or allowed(row, policy)):
        raise Failure("CONFLICT")
    return row


def start(tx, op, intent, sender, until, policy, lease=None, cause=None):
    row = validate(tx.db, op, policy, lease)
    previous = latest(tx.db, op)
    if previous and (not lease or previous.status != "absent"):
        raise Failure("CONFLICT")
    if row and (
        row["intent"] != intent
        or row["status"] not in ("queued", "absent")
        or (lease and row["due"] > time.time())
    ):
        raise Failure("CONFLICT")
    if row:
        # The sender can be descheduled after the final database check.
        # Carry the earlier expiry into the process's monotonic dispatch token.
        remaining = min(row["expires"], row["created"] + policy.age) - time.time()
        until = min(until, time.monotonic() + remaining)
    n = previous.number + 1 if previous else 1
    generation = previous.generation + 1 if previous else 1
    tx.db.execute(
        """INSERT INTO attempts(operation,number,generation,status,intent,sender,lease,started,until,boot,quarantine) VALUES(?,?,?,'started',?,?,?,?,?,?,0)""",
        (
            op,
            n,
            generation,
            intent,
            sender,
            lease.generation if lease else None,
            time.time(),
            until,
            BOOT,
        ),
    )
    tx.db.execute(
        "UPDATE outbox SET status='started',due=? WHERE id=?",
        (
            min(
                time.time() + until - time.monotonic(),
                row["expires"],
                row["created"] + policy.age,
            )
            if row
            else until,
            op,
        ),
    )
    if getattr(tx, "token", None) and not lease:
        tx.db.execute(
            "UPDATE attempts SET execution=? WHERE operation=? AND number=?",
            (tx.token.execution, op, n),
        )
    attempt_event(tx, op, n, "attempt.started", cause=cause)
    return latest(tx.db, op)


def expired(attempt):
    return attempt.boot != BOOT or attempt.until <= time.monotonic()


def check_send(db, attempt, policy, lease):
    validate(db, attempt.operation, policy, lease)
    if (
        attempt.status != "started"
        or expired(attempt)
        or attempt.lease != (lease.generation if lease else None)
        or latest(db, attempt.operation) != attempt
    ):
        raise Failure("CONFLICT")


def record(tx, attempt, outcome, policy, *, lease=None, inspect=False, finished=False):
    db = tx.db
    op, n, g = attempt.operation, attempt.number, attempt.generation
    origin = "inspection" if inspect else "sender"
    proof = outcome.proof[:512]
    key = json.dumps([origin, outcome.status, proof])
    db.execute(
        "INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?,?,?,?)",
        (uid(), op, n, key, origin, outcome.status, proof, time.time()),
    )
    current = latest(db, op)
    if lease:
        try:
            lease.check(db)
        except Failure:
            return "fenced"
    if current and current.status == "resolved":
        return "stale"
    if current != attempt:
        if inspect and outcome.status == "confirmed" and current.number > n:
            db.execute(
                "UPDATE outbox SET quarantine=1,stop='contradictory success' WHERE id=?",
                (op,),
            )
        return "stale"
    tx.execution = db.execute(
        "SELECT execution FROM attempts WHERE operation=? AND number=?", (op, n)
    ).fetchone()[0]
    state = outcome.status
    if inspect:
        tx.event("attempt.inspected", op, n)
        if current.status == "confirmed":
            return current.status
        if state != "confirmed":
            if current.status == "started" and expired(current):
                if not (
                    finished and outcome.settled and state in ("absent", "rejected")
                ):
                    state = "uncertain"
            elif not (
                current.status == "uncertain"
                and finished
                and outcome.settled
                and state in ("absent", "rejected")
            ):
                state = current.status
    elif (
        current.status != "started"
        or expired(current)
        or (current.lease != (lease.generation if lease else None))
    ):
        return "stale"
    if state not in ("started", "absent", "rejected", "confirmed", "uncertain"):
        raise ValueError("Unknown outcome")
    if state == "confirmed" and current.status in ("absent", "rejected"):
        db.execute(
            "UPDATE outbox SET stop='contradictory success',quarantine=1 WHERE id=?",
            (op,),
        )
    if state != current.status:
        g += int(state == "uncertain")
        db.execute(
            "UPDATE attempts SET status=?,generation=? WHERE operation=? AND number=?",
            (state, g, op, n),
        )
        db.execute("UPDATE outbox SET status=? WHERE id=?", (state, op))
        attempt_event(tx, op, n, "attempt." + state)
    if (
        state == "confirmed"
        and proof
        and db.execute("SELECT 1 FROM outbox WHERE id=?", (op,)).fetchone()
    ):
        db.execute("INSERT OR IGNORE INTO mirrors VALUES(?,?)", (op, proof))
    if state in ("confirmed", "rejected"):
        db.execute("DELETE FROM sync_files WHERE operation=?", (op,))
    elif db.execute("SELECT 1 FROM outbox WHERE id=?", (op,)).fetchone():
        defer(tx, op, policy, proof)
    return state


def resolve(tx, actor, operation):
    """Close the local delivery without asserting anything about remote success."""
    db = tx.db
    row = db.execute("SELECT * FROM outbox WHERE id=?", (operation,)).fetchone()
    attempt = latest(db, operation)
    if (
        not row
        and attempt
        and attempt.status in ("started", "uncertain")
        and db.execute("SELECT 1 FROM actions WHERE id=?", (operation,)).fetchone()
    ):
        if not claims.gone(attempt.sender):
            raise Failure("CONFLICT", message="Sender may still be running")
        db.execute(
            "UPDATE attempts SET generation=generation+1,status='resolved',quarantine=0 WHERE operation=? AND number=?",
            (operation, attempt.number),
        )
        db.execute("DELETE FROM merge_locks WHERE operation=?", (operation,))
        attempt_event(tx, operation, attempt.number, "sync.resolved")
        from . import actions

        action, topic = db.execute("SELECT action,subject FROM actions WHERE id=?", (operation,)).fetchone()
        if action == "pr merge":
            actions.held_merge(tx, topic)
        return f"{operation} · resolved locally · no resend"
    if (
        not row
        or row["stop"] in ("expired", "resolved")
        or not (
            row["stop"]
            or row["quarantine"]
            or row["status"] in ("uncertain", "rejected")
        )
    ):
        if re.fullmatch(r"m\d+(@\d+)?", operation):
            question = db.execute(
                """SELECT 1 FROM messages m JOIN current_obligations o ON o.subject=m.id
                   WHERE m.number=? AND o.seat=? AND o.closed IS NULL AND o.needs_response""",
                (int(operation[1:].partition("@")[0]), actor),
            ).fetchone()
            raise Failure(
                "CONFLICT",
                message=f"{operation} is a message, not a stuck sync ID. A reply closes a question. "
                        "An ack closes other mail",
                next=f'aos inbox reply {operation} "<answer>" --local' if question else f"aos ack {operation}",
            )
        raise Failure("CONFLICT", message="Expected a stuck message sync ID")
    if (
        attempt
        and attempt.status in ("started", "uncertain")
        and not claims.gone(attempt.sender)
    ):
        raise Failure("CONFLICT", message="Sender may still be running")
    db.execute(
        "UPDATE attempts SET generation=generation+1,status='resolved',quarantine=0 WHERE operation=? AND status IN ('started','uncertain')",
        (operation,),
    )
    db.execute(
        "UPDATE outbox SET stop='resolved',quarantine=0 WHERE id=?", (operation,)
    )
    db.execute("DELETE FROM sync_files WHERE operation=?", (operation,))
    sync_event(
        tx,
        operation,
        "sync.resolved",
        row["subject"],
        row["rev"],
        operation=operation,
        attempt=attempt.number if attempt else None,
    )
    return f"{operation} · resolved locally · no resend"

"""Which direct mail T3 carries to an unreachable machine, and what the seats learn about copies.

`aos.integrations.t3.fallback` makes the attempts. Load this module only if `claims.serving` is true.
"""

import time

from . import claims, content, machines, mail
from .store import Failure, uid

# One marker without an end for each message: sending, sent, uncertain or not delivered.
KIND = "t3-copy"
VOID = "t3-void"
BATCH_SECONDS = 45
# Mail from one seat to the other seat of the topic. Notices have no author seat, and boards and lanes no such topic.
# Mail from before the last contact came by the normal way. Mail that the recipient has seen needs no copy.
MAIL = """SELECT m.id,m.number,m.rev,p.title,a.id AS author,a.alias AS sender,s.id AS seat,s.alias,s.execution,t.thread,
            (SELECT f.id FROM revisions r JOIN files f ON f.id=r.body WHERE r.subject=m.id AND r.rev=m.rev) AS body
          FROM threads t JOIN seats s ON s.id=t.seat JOIN obligations o ON o.seat=s.id
          JOIN messages m ON m.id=o.subject AND m.rev=o.rev JOIN mail p ON p.subject=m.id AND p.rev=m.rev
          JOIN seats a ON a.id=p.author
          WHERE t.provider=? AND p.created>? AND o.closed IS NULL AND o.acknowledged IS NULL AND o.shown_at IS NULL AND o.expires>unixepoch()
            AND m.topic='dm:'||min(a.id,s.id)||':'||max(a.id,s.id) AND (s.retired IS NULL OR s.auto_memberships IS NOT NULL)
            AND coalesce((SELECT holder FROM leases WHERE kind='t3-copy' AND key=m.id),'')=? ORDER BY m.number"""


def outages(here, project):
    return [found for found in machines.outages(here) if project in (found.projects or ()) and found.since is not None
            and time.time() - found.since >= machines.LIMIT]


def rows(db, found, state=""):
    return db.execute(MAIL, (machines.provider(found.name), found.since, state)).fetchall()


def due(store):
    """Whether a worker has a message to carry, or has to settle the attempt of a worker that died."""
    lost = outages(store.machine_id, store.project)
    return bool(lost) and not store.db.execute(
        "SELECT 1 FROM leases WHERE kind='carry' AND key=? AND boot=? AND until>?",
        (store.project, claims.BOOT, time.monotonic())
    ).fetchone() and any(rows(store.db, found, state) for found in lost for state in ("", "sending"))


def run(store, hub, carrier, root, project, reserved=None):
    """Carry each message once. The lease of the project keeps a second worker out."""
    deadline = time.monotonic() + BATCH_SECONDS - carrier.SECONDS - 2
    lease = store.write(lambda tx: claims.acquire(tx, "carry", store.project, uid(), BATCH_SECONDS, reserved))
    if not lease:
        return
    try:
        store.write(tidy)
        for found in outages(store.machine_id, store.project):
            # An earlier worker saved the intent and died. T3 can have the message.
            for row in rows(store.db, found, "sending"):
                store.write(lambda tx: finish(tx, lease, found, row, "uncertain", ""))
            record = machines.read(store.machine_id.directory, found.machine) or {}
            for row in rows(store.db, found):
                if time.monotonic() >= deadline:
                    return
                label = mail.label(row["number"], row["rev"])
                head = (f"AOS message {label} from {row['sender']}, not from the user. "
                        f"AOS on {hub} cannot reach {found.name}, so T3 carries this copy.\n"
                        f"Your inbox shows {label} after the connection returns. Do the work once. "
                        f"Reply with: aos inbox reply {label}")
                try:
                    body = content.read(store, row["body"]).decode(errors="replace") if row["body"] else ""
                except (Failure, OSError, ValueError):
                    # The marker ends the attempts, so that a damaged message does not hold up the others.
                    store.write(lambda tx: finish(tx, lease, found, row, "not delivered", "its body cannot be read"))
                    continue
                result = carrier.carry(
                    root, record.get("environment"), row["thread"],
                    carrier.text(head, row["title"], body if body != row["title"] else ""),
                    lambda: store.write(lambda tx: intend(tx, lease, found, row)), project)
                if result:
                    store.write(lambda tx: finish(tx, lease, found, row, *result))
    finally:
        store.write(lambda tx: lease.renew(tx.db, 0))


def tidy(tx):
    """A closed message is never carried, so its marker has no more use."""
    tx.db.execute("DELETE FROM leases WHERE kind=? AND NOT EXISTS("
                  "SELECT 1 FROM obligations o WHERE o.subject=leases.key AND o.closed IS NULL)", (KIND,))


def current(tx, found, row):
    """Whether the machine is still away and the message still waits for the same execution."""
    return machines.outage(tx.machine_id, found.machine) and any(
        (other["id"], other["execution"], other["thread"]) == (row["id"], row["execution"], row["thread"])
        for other in rows(tx.db, found))


def intend(tx, lease, found, row):
    lease.check(tx.db)
    return bool(current(tx, found, row)) and mark(tx, row["id"], "sending")


def mark(tx, subject, state):
    return bool(tx.db.execute("INSERT OR IGNORE INTO leases VALUES(?,?,?,?,0,1)",
                              (KIND, subject, state, claims.BOOT)).rowcount)


def unseen(tx, row):
    return tx.db.execute("""SELECT 1 FROM obligations WHERE seat=? AND subject=? AND rev=? AND closed IS NULL
                            AND acknowledged IS NULL AND shown_at IS NULL""", (row["seat"], row["id"], row["rev"])).fetchone()


def finish(tx, lease, found, row, state, reason):
    lease.check(tx.db)
    if not mark(tx, row["id"], state):
        tx.db.execute("UPDATE leases SET holder=? WHERE kind=? AND key=?", (state, KIND, row["id"]))
    if (state == "sent" or not machines.outage(tx.machine_id, found.machine) or not unseen(tx, row)
            or not tx.db.execute("SELECT 1 FROM seats WHERE id=? AND retired IS NULL", (row["author"],)).fetchone()):
        return
    said = f"not delivered · T3: {reason}" if state == "not delivered" else "T3 may have carried a copy"
    mail.notice(tx, row["author"], f"{mail.label(row['number'], row['rev'])} to {row['alias']} · {said} · "
                f"AOS does not try T3 again · the inbox shows it after {found.name} returns")


def attend(store, records):
    publish(store)
    void(store, records)


def publish(store):
    """Save the threads of leads, and of parents of seats on other machines, for the links."""
    leads = tuple(store.routing.scope_roles.values()) if store.routing else ()
    found = {alias: [thread, execution] for alias, thread, execution in store.db.execute(
        f"""SELECT s.alias,t.thread,s.execution FROM threads t JOIN seats s ON s.id=t.seat
            WHERE t.provider='t3' AND s.retired IS NULL AND s.alias IS NOT NULL
              AND (s.role IN ({','.join('?' * len(leads))}) OR EXISTS(
                   SELECT 1 FROM seats c JOIN threads r ON r.seat=c.id
                   WHERE c.parent=s.id AND c.retired IS NULL AND r.provider GLOB 't3@*'))""", leads)}
    machines.write_threads(store.machine_id.directory, store.project, found)


def void(store, records):
    """Tell a recipient that a copy from T3 never became mail."""
    known = {f"{machine}/{item['label']}": item["to"] for machine, record in records.items() if record
             for item in record.get("voids", ()) if item["project"] == store.project}
    told = {key for key, in store.db.execute("SELECT key FROM leases WHERE kind=?", (VOID,))}
    for key in known.keys() - told:
        store.write(lambda tx: void_notice(tx, key, known[key]))
    if None not in records.values() and (old := told - known.keys()):
        store.write(lambda tx: tx.db.executemany(
            "DELETE FROM leases WHERE kind=? AND key=?", [(VOID, key) for key in old]) and None)


def void_notice(tx, key, alias):
    if not tx.db.execute("INSERT OR IGNORE INTO leases VALUES(?,?,'',?,0,1)", (VOID, key, claims.BOOT)).rowcount:
        return
    seat = tx.db.execute("SELECT id FROM seats WHERE alias=?", (alias,)).fetchone()
    if seat:
        mail.notice(tx, seat[0], f"{key.partition('/')[2]} is void · T3 carried a copy, but AOS never accepted it · "
                    "do not act on it", urgent=True)

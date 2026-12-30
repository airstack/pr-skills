"""The other machines of this fleet, as hub processes see them.

The server writes one record for each machine and one for itself. Every other process only reads.
Load this module only if `claims.serving` is true. A hub without machines never needs it, also with a server.
"""

from dataclasses import dataclass
import fcntl
import json
import os
import re
import time

from . import claims, mail
lazy from . import fallback

LIMIT = 30
NOTICE_SECONDS = 300
# A process that checks many seats reads the directory once in this time.
KEEP_SECONDS = 1
# The key of the notice about a pin. A machine ID is never this word.
PIN = "pin"
NEW = dict(v=1, generation=0, boot=None, contact=None, gone=[], projects=[], environment=None)


def directory(home):
    return home / "serve" / claims.SERIES


def provider(name):
    """The thread provider of a machine. An older version does not know it, so it leaves the thread alone."""
    return "t3@" + name


def contact():
    """The `contact` field for a request that arrived now."""
    return dict(mono=time.monotonic(), boot=claims.BOOT, wall=time.time())


def _load(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) and value["v"] == 1 else None
    except (OSError, ValueError, KeyError, RecursionError):
        return None


def _save(path, value):
    """Replace a file as a whole, so that a reader never sees a part of it."""
    draft = path.with_name(f".{path.name}.{os.getpid()}")
    draft.unlink(missing_ok=True)
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w") as file:
        json.dump(value, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(draft, path)


def _folder(folder):
    for path in (folder.parent, folder):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)


BOOT_ID = re.compile("[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def boot_id(value):
    """Linux writes this form. Any other text could prove that a live process ended."""
    return isinstance(value, str) and bool(BOOT_ID.fullmatch(value))


def process_id(value):
    parts = value.split("/") if isinstance(value, str) else ()
    return (len(parts) == 4 and boot_id(parts[0]) and bool(re.fullmatch(r"[!-~]+", parts[1]))
            and all(re.fullmatch("[0-9]+", part) for part in parts[2:]))


def _number(value):
    return type(value) in (int, float) and 0 <= value < float("inf")


def _valid(record, machine):
    """A wrong boot ID or process could prove that a live process ended."""
    try:
        contact = record["contact"]
        return (record["id"] == machine and isinstance(record["name"], str) and type(record["generation"]) is int
                and (record["boot"] is None or boot_id(record["boot"]))
                and isinstance(record["gone"], list) and all(map(process_id, record["gone"]))
                and isinstance(record["projects"], list) and all(isinstance(p, str) for p in record["projects"])
                and _number(record.get("returned", 0))
                and (contact is None or boot_id(contact["boot"]) and _number(contact["mono"]) and _number(contact["wall"])))
    except (KeyError, TypeError):
        return False


def read(folder, machine):
    """The record of one machine. None means missing or unreadable, so its state is unknown."""
    record = _load(folder / "machines" / f"{machine}.json")
    return record if _valid(record, machine) else None


def write(folder, machine, **fields):
    """Change some fields of a record and keep the others. Return the record.

    Return None and change nothing if the fields come from an older link generation, or if they
    have another boot ID without a newer generation. The first write must include `name`.
    Raise ValueError for fields that no reader would accept.
    """
    _folder(folder)
    machines = folder / "machines"
    machines.mkdir(mode=0o700, exist_ok=True)
    with os.fdopen(os.open(machines / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)) as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        old = read(folder, machine) or NEW
        record = old | fields | dict(v=1, id=machine)
        newer = record["generation"] - old["generation"]
        if newer < 0 or not newer and old["boot"] not in (None, record["boot"]):
            return
        if not _valid(record, machine):
            raise ValueError("Invalid machine record")
        now, before = record["contact"], old["contact"]
        if old["boot"] not in (None, record["boot"]):
            record["returned"] = time.time()
        elif now and (not before or before["boot"] != now["boot"] or now["mono"] - before["mono"] > LIMIT):
            # Thread samples from before this time say nothing about the machine now.
            record["returned"] = now["wall"]
        _save(machines / f"{machine}.json", record)
        return record


def read_server(folder):
    return _load(folder / "server.json")


def write_server(folder):
    """Name this process as the running server."""
    _folder(folder)
    _save(folder / "server.json", dict(v=1, process=claims.identity(), started=time.time()))


def write_pins(folder, pins):
    """Name each allowed project whose checkout does not run the release series. The value is the reason."""
    if pins != read_pins(folder):
        _save(folder / "pins.json", dict(v=1, projects=pins))


def read_pins(folder):
    return (_load(folder / "pins.json") or {}).get("projects", {})


def write_threads(folder, project, threads):
    """The hub threads that a link may use for its T3 fallback, as alias to thread and execution."""
    if threads != read_threads(folder, project):
        _save(folder / f"threads-{project}.json", dict(v=1, threads=threads))


def read_threads(folder, project):
    return (_load(folder / f"threads-{project}.json") or {}).get("threads", {})


def records(folder):
    return {path.stem: read(folder, path.stem) for path in (folder / "machines").glob("[!.]*.json")}


def gone(here, machine, process):
    """Whether a process of another machine has ended. Only its link can say so."""
    record = read(here.directory, machine)
    return bool(record) and process_id(process) and (process in record["gone"]
                             or record["boot"] is not None and process.split("/")[0] != record["boot"])


@dataclass(frozen=True)
class Outage:
    machine: str
    name: str
    since: float | None
    reason: str = "unreachable"
    projects: tuple | None = ()  # None if the record is unreadable.

    def __str__(self):
        if self.since is None:
            return self.reason
        at = time.gmtime(self.since)
        day = "" if at[:3] == time.gmtime()[:3] else "%Y-%m-%d "
        return self.reason + time.strftime(f" since {day}%H:%M UTC", at)


def _down(folder):
    server = read_server(folder)
    try:
        return claims.gone(server["process"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return True


def _known(here):
    now = time.monotonic()
    if now >= here.until:
        here.records, here.down, here.until = records(here.directory), None, now + KEEP_SECONDS
    return here.records


def outage(here, machine, sampled=None):
    """Why this process cannot know the state of a machine now, or None.

    `sampled` is the time of the thread sample that the caller wants to use.
    """
    record = _known(here).get(machine)
    if not record:
        return Outage(machine, machine, None, projects=None)
    if here.project not in record["projects"]:
        return Outage(machine, record["name"], None, "removed from this project", tuple(record["projects"]))
    last = record["contact"]
    if last and last["boot"] == claims.BOOT and time.monotonic() - last["mono"] <= LIMIT:
        if sampled is not None and sampled < record.get("returned", 0):
            return Outage(machine, record["name"], None, "state unknown until the next thread read",
                          tuple(record["projects"]))
        return
    if here.down is None:
        here.down = _down(here.directory)
    return Outage(machine, record["name"], last and last["wall"],
                  "aos serve is down" if here.down else "unreachable", tuple(record["projects"]))


def outages(here):
    return [found for machine in sorted(_known(here)) if (found := outage(here, machine))]


def active(db, machine):
    return [alias for alias, in db.execute(
        """SELECT s.alias FROM seats s JOIN executions e ON e.id=s.execution
           WHERE s.retired IS NULL AND s.role IS NOT NULL
             AND CASE WHEN json_valid(e.instance) THEN json_extract(e.instance,'$[0]') END=? ORDER BY s.number""", (machine,))]


def held(db, machine, board=None):
    """How many active seats and claimed assignments are on a machine."""
    return tuple(db.execute(
        """SELECT count(*),coalesce(sum((SELECT count(*) FROM assignments a WHERE a.claimant=s.id
                  AND a.status='claimed' AND (:board IS NULL OR a.board=:board))),0)
           FROM seats s JOIN executions e ON e.id=s.execution
           WHERE s.retired IS NULL AND s.role IS NOT NULL
             AND CASE WHEN json_valid(e.instance) THEN json_extract(e.instance,'$[0]') END=:machine
             AND (:board IS NULL OR EXISTS(SELECT 1 FROM members m WHERE m.seat=s.id AND m.board=:board))""",
        dict(machine=machine, board=board),
    ).fetchone())


def describe(db, found, board=None):
    seats, work = held(db, found.machine, board)
    return (f"{found.name} · {found} · {seats} seat{'s' if seats != 1 else ''}, "
            f"{work} assignment{'s' if work != 1 else ''}")


def summary(db, here, board=None):
    """One line for each unreachable machine of this project."""
    if not claims.serving(here):
        return []
    return [describe(db, found, board) for found in outages(here)
            if here.project in (found.projects or ()) or held(db, found.machine)[0]]


def attend(store):
    """One duty turn: drop samples from before an outage, and open or end the notices about machines.

    The server opens no project database, so a hub wait also saves the threads that a link may need.
    """
    here, db = store.machine_id, store.db
    found = {item.machine: item for item in outages(here)}
    for machine, record in _known(here).items():
        if record and machine not in found and db.execute(
            "SELECT 1 FROM threads WHERE provider=? AND refreshed_at<? LIMIT 1",
            (provider(record["name"]), record.get("returned", 0)),
        ).fetchone():
            store.write(lambda tx: forget(tx, provider(record["name"]), record["returned"]))
    # A marker without an end, so that a restart of the hub does not repeat the notice.
    told = dict(db.execute("SELECT key,holder FROM leases WHERE kind='outage'").fetchall())
    # An unreadable record proves nothing. A removed project has no outage.
    lost = {key for key, item in found.items() if item.projects is None or store.project in item.projects}
    pin = read_pins(here.directory).get(store.project)
    for machine in told.keys() - lost - ({PIN} if pin else set()):
        store.write(lambda tx: end(tx, machine))
    if pin and PIN not in told:
        store.write(lambda tx: notify(
            tx, PIN, f"Calls from other machines are refused · this project uses {pin}, which may not know their seats · "
            "go back to the series pin, or remove the machines with aos serve remove"))
    for item in found.values():
        if (item.machine not in told and item.machine in lost and item.since is not None
                and time.time() - item.since >= NOTICE_SECONDS):
            store.write(lambda tx: notify(
                tx, item.machine, describe(tx.db, item) + " · its work stays claimed · run aos serve status, then wait, "
                "or reassign with aos board assign <topic> --role <role> --from <alias>"))
    fallback.attend(store, _known(here))


def forget(tx, name, returned):
    """The next refresh reads these threads first. A wake hold stays."""
    tx.db.execute(
        """UPDATE threads SET status='unknown',availability=NULL,restriction=NULL,settled=NULL,settled_at=NULL,
           archived=NULL,active_run=NULL,refreshed_at=NULL WHERE provider=? AND refreshed_at<?""", (name, returned))


def notify(tx, key, title):
    leads = tx.db.execute(
        """SELECT * FROM presence WHERE role=? AND (retired IS NULL OR auto_memberships IS NOT NULL)
           ORDER BY retired IS NOT NULL,number""", (tx.routing.supervisor if tx.routing else None,)
    ).fetchall()
    # A supervisor on a lost machine cannot read it.
    lead = next((row for row in leads if not claims.away(row, tx.machine_id, sample=False)), leads[0] if leads else None)
    if not lead or not tx.db.execute(
        "INSERT OR IGNORE INTO leases VALUES('outage',?,'',?,0,1)", (key, claims.BOOT)
    ).rowcount:
        return
    subject = mail.notice(tx, lead["id"], title, urgent=True)
    tx.db.execute("UPDATE leases SET holder=? WHERE kind='outage' AND key=?", (subject, key))


def end(tx, machine):
    row = tx.db.execute("DELETE FROM leases WHERE kind='outage' AND key=? RETURNING holder", (machine,)).fetchone()
    for event, subject, rev, seat in tx.db.execute(
        "UPDATE obligations SET closed='acted' WHERE subject=? AND closed IS NULL RETURNING event,subject,rev,seat",
        (row and row[0],),
    ).fetchall():
        tx.event("inbox.closed", subject, rev, seat=seat, topic="system:" + seat, cause=event, reason="acted")

"""Private mailbox store. Always acquire the fleet lock before opening SQLite (#189)."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing, contextmanager

import aos_seatrec
import aos_state as state

SCHEMA = """
CREATE TABLE identity(fleet TEXT, epoch INTEGER, token TEXT, version INTEGER);
CREATE TABLE message(
 id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, target TEXT NOT NULL,
 slot TEXT NOT NULL, op TEXT NOT NULL, prior INTEGER UNIQUE REFERENCES message(id),
 sender TEXT NOT NULL, execution TEXT NOT NULL, created TEXT NOT NULL,
 body TEXT NOT NULL, notify INTEGER NOT NULL);
CREATE TABLE current(id INTEGER PRIMARY KEY REFERENCES message(id), persistent INTEGER NOT NULL);
CREATE INDEX by_type ON current(persistent,id);
CREATE TABLE audience(id INTEGER REFERENCES message(id), seat TEXT, pending INTEGER DEFAULT 1, PRIMARY KEY(id,seat));
CREATE INDEX pending_events ON audience(id) WHERE pending=1;
CREATE INDEX outstanding ON audience(seat,pending,id);
CREATE TABLE receipt(id INTEGER REFERENCES message(id), seat TEXT, execution TEXT,
 seen TEXT NOT NULL, ack TEXT, PRIMARY KEY(id,seat,execution));
CREATE VIEW live AS SELECT message.* FROM current JOIN message USING(id);
"""


def sync_directory(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@contextmanager
def database(data, *, create=False, changes=None):
    """Caller holds fleet.lock. An incomplete bootstrap must never reset existing controls."""
    path = state.path().with_name("inbox.sqlite3")
    token = data.get("inbox")
    fresh = "inbox" not in data
    if fresh:
        if path.exists():
            raise ValueError("orphan inbox database: recover matched fleet and inbox")
        if not create:
            yield None
            return
        token = state.key("mail")
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    elif not token or not path.is_file():
        raise ValueError("missing inbox database: restore matching authority")
    identity = (data["fleet"], data["epoch"], token, 1)
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=1)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if fresh:
                db.executescript(SCHEMA)
                db.execute("INSERT INTO identity VALUES(?,?,?,?)", identity)
                db.commit()
                sync_directory(path.parent)
                data["inbox"] = token
                state.save(state.path(), data)
                sync_directory(path.parent)
            if db.execute("SELECT * FROM identity").fetchall() != [identity]:
                raise ValueError("inbox authority mismatch")
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN")
                baseline = db.total_changes
                yield db
            if channel := state.aos_env.shadow():
                channel.inbox(db.total_changes - baseline, changes or {})
    except sqlite3.Error as exc:
        raise ValueError("inbox database unavailable or invalid") from exc


@contextmanager
def locked():
    file = state.path()
    if not file.is_file():
        raise state.Refused("missing fleet state")
    with state.observed_lock("fleet", aos_seatrec.locked(file)):
        yield state.read()


def targets(seat, kind):
    values = set(seat.get(kind + "s", []))
    if first := seat.get("scope", {}).get(kind):
        values.add(first)
    return values


def scopes(seat):
    result = {("fleet", "*"), ("seat", seat["id"])}
    if seat.get("lane"):
        result.add(("lane", seat["lane"]))
    return result


def membership(seat):
    return scopes(seat) | {(k, str(n)) for k in ("pr", "issue") for n in targets(seat, k)}


def check_locked(data, seat, actions=(), *, pr=None, issues=(), monitor=False, lane=None):
    """Resolve the actual operation, without applying unrelated PR holds to a lane poll."""
    if seat.get("skill") == "pr-reviewer" and {"commit", "push"}.intersection(actions):
        from aos_review import check_reader_write

        check_reader_write(data, seat, pr)
    relevant = scopes(seat)
    if lane:
        relevant.add(("lane", lane))
    if not monitor:
        if pr is not None:
            relevant.add(("pr", str(pr)))
        elif not issues:
            relevant.update(("pr", str(n)) for n in targets(seat, "pr"))
        relevant.update(("issue", str(n)) for n in (issues or targets(seat, "issue")))
        assignment = seat.get("scope", {})
        if (pr is None or assignment.get("pr") in (None, pr)) and (assigned := assignment.get("issue")):
            relevant.add(("issue", str(assigned)))
            relevant.update(("issue", str(n)) for n in seat["scope"].get("additionalIssues", []))
    with database(data) as db:
        if db is None:
            return
        slots = {"pause", *("hold." + a for a in actions)}
        for row in db.execute(
            "SELECT id,scope,target,slot FROM current CROSS JOIN message USING(id) WHERE persistent=1 AND op='control' ORDER BY id"
        ):
            if row["slot"] in slots and (row["scope"], row["target"]) in relevant:
                raise state.Refused(f"blocked|{row['id']}|{row['scope']}|{row['target']}|{row['slot']}")


def check(actions=(), **work):
    import aos_binding

    with locked() as data:
        seat, _ = aos_binding.resolve(data, write=True)
        aos_binding.check_legacy_pause(seat)
        check_locked(data, seat, actions, **work)


def linked_issues(pr):
    """Read GitHub before locking. Include Refs alongside step 6's verified links."""
    import json
    import re
    import subprocess

    if pr <= 0:
        raise ValueError("invalid PR")
    try:
        view = subprocess.run(
            ["gh", "pr", "view", str(pr), "--json", "body,closingIssuesReferences"],
            capture_output=True,
            timeout=30,
            check=True,
        )
        info = json.loads(view.stdout)
        refs = info["closingIssuesReferences"]
        if not isinstance(refs, list) or len(refs) >= 100:
            raise ValueError("missing or potentially truncated closing links")
        issues = [r["number"] for r in refs]
        if any(type(n) is not int or n <= 0 for n in issues):
            raise ValueError("invalid closing link")
        # Retargeting can drop only some closing links. Include unresolved
        # declarations before any write, without re-saving the body here.
        body = re.sub(r"`[^`\n]*`", "", info["body"])
        issues.extend(
            int(n) for n in re.findall(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):? *#([0-9]+)", body, re.I)
        )
        # Read every local number on a Refs line, including "Refs: #1, #2, and #3".
        # Keep owner/repo#N out of the local issue namespace.
        for refs in re.findall(r"\brefs?\b[ \t]*:?[ \t]*([^\r\n]*)", body, re.I):
            issues.extend(map(int, re.findall(r"(?<![\w./-])#([0-9]+)", refs)))
    except (KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise ValueError("cannot verify closing links") from exc
    return sorted(set(issues))


def check_write(pr, update):
    import sys
    import re

    issues = linked_issues(pr)
    if not update:
        report = sys.stdin.read()
        match = re.search(r"^OK declared=\[[0-9 ]*\] linked=\[([0-9 ]*)\]", report, re.M)
        if not match and not report.startswith("SKIP base="):
            raise ValueError("missing verified closing links")
        linked = list(map(int, match[1].split())) if match else []
        issues.extend(linked)
        if len(linked) >= 100 or any(n <= 0 for n in linked):
            raise ValueError("invalid or potentially truncated closing links")
    import aos_binding
    import aos_scheduler

    with locked() as data:
        seat, _ = aos_binding.resolve(data, write=True)
        aos_binding.check_legacy_pause(seat)
        if data.get("roots") and not os.environ.get("AOS_LANDING_GENERATION"):
            action, sid = aos_scheduler.admit(data, "merge", issues, [pr])
            if action != "merge":
                raise state.Refused(f"ADMIT|{action}|seat={sid}")
        check_locked(data, seat, ("commit", "push") if update else ("merge",), pr=pr, issues=issues)

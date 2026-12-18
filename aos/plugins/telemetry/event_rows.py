"""API 2 event row snapshots for the scoped observability feed.

Callers open a consistent read transaction with row_factory=sqlite3.Row and
pass it here. Scope (source/generation filtering) is the caller's responsibility.
No CLI imports, no store writer imports, stdlib only.
"""

from __future__ import annotations

import base64
import json
import sqlite3

# Entity type codes matching aos/observe/store.py
_E_TRACE = 1
_E_SPAN = 2
_E_EVENT = 3
_E_WORK = 4
_E_LOG = 5


def snapshot(db: sqlite3.Connection, entity: int, key: int) -> dict | None:
    """Return serialized snapshot for one entity row, or None if absent.

    db      open read transaction with row_factory=sqlite3.Row
    entity  1=trace 2=span 3=event 4=work(by trace_key) 5=log_ref
    key     entity_key from the changes table; for entity 4 this is trace_key

    Returns a plain dict with stable numeric ids, lower-hex binary blobs and
    base64url aliases. Never returns raw log contents, local segment paths,
    repository bodies or secrets.
    """
    if entity == _E_TRACE:
        return _trace(db, key)
    if entity == _E_SPAN:
        return _span(db, key)
    if entity == _E_EVENT:
        return _event(db, key)
    if entity == _E_WORK:
        return _work(db, key)
    if entity == _E_LOG:
        return _log(db, key)
    return None


# -- entity serializers -------------------------------------------------------


def _trace(db: sqlite3.Connection, trace_key: int) -> dict | None:
    row = db.execute(
        "SELECT id, trace_id, alias, operation_id, started_us,"
        " duration_us, status, exit_code, last_seen_us,"
        " resource_id, context_id"
        " FROM traces WHERE id=?",
        (trace_key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "entity": "trace",
        "id": row["id"],
        "trace_id": _hex(row["trace_id"]),
        "alias": _b64(row["alias"]),
        "operation": _str(db, row["operation_id"]),
        "started_us": row["started_us"],
        "duration_us": row["duration_us"],
        "status": row["status"],
        "exit_code": row["exit_code"],
        "last_seen_us": row["last_seen_us"],
        "resource": _resource(db, row["resource_id"]),
        "context": _context(db, row["context_id"]),
    }


def _span(db: sqlite3.Connection, span_key: int) -> dict | None:
    row = db.execute(
        "SELECT id, trace_key, span_id, parent_span_id,"
        " operation_id, kind, started_us, duration_us,"
        " status, outcome, code_id, input_bytes, output_bytes, attributes"
        " FROM spans WHERE id=?",
        (span_key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "entity": "span",
        "id": row["id"],
        "trace": _trace_ref(db, row["trace_key"]),
        "span_id": _hex(row["span_id"]),
        "parent_span_id": _hex(row["parent_span_id"]),
        "operation": _str(db, row["operation_id"]),
        "kind": row["kind"],
        "started_us": row["started_us"],
        "duration_us": row["duration_us"],
        "status": row["status"],
        "outcome": row["outcome"],
        "code": _str(db, row["code_id"]),
        "input_bytes": row["input_bytes"],
        "output_bytes": row["output_bytes"],
        "attributes": _attrs(row["attributes"]),
    }


def _event(db: sqlite3.Connection, event_key: int) -> dict | None:
    row = db.execute(
        "SELECT id, span_key, at_us, type_id, severity, code_id, attributes"
        " FROM events WHERE id=?",
        (event_key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "entity": "event",
        "id": row["id"],
        "span": _span_ref(db, row["span_key"]),
        "at_us": row["at_us"],
        "type": _str(db, row["type_id"]),
        "severity": row["severity"],
        "code": _str(db, row["code_id"]),
        "attributes": _attrs(row["attributes"]),
    }


def _work(db: sqlite3.Connection, trace_key: int) -> dict | None:
    rows = db.execute(
        "SELECT work_type, number, relationship FROM trace_work"
        " WHERE trace_key=? ORDER BY work_type, number, relationship",
        (trace_key,),
    ).fetchall()
    if not rows:
        return None
    return {
        "entity": "work",
        "trace_key": trace_key,
        "links": [
            {
                "work_type": r["work_type"],
                "number": r["number"],
                "relationship": r["relationship"],
            }
            for r in rows
        ],
    }


def _log(db: sqlite3.Connection, log_key: int) -> dict | None:
    row = db.execute(
        "SELECT id, span_key, length FROM log_refs WHERE id=?",
        (log_key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "entity": "log",
        "id": row["id"],
        "span": _span_ref(db, row["span_key"]),
        "length": row["length"],
    }


# -- reference helpers --------------------------------------------------------


def _trace_ref(db: sqlite3.Connection, trace_key: int) -> dict:
    row = db.execute(
        "SELECT trace_id, alias FROM traces WHERE id=?", (trace_key,)
    ).fetchone()
    if row is None:
        return {"trace_id": None, "alias": None}
    return {"trace_id": _hex(row["trace_id"]), "alias": _b64(row["alias"])}


def _span_ref(db: sqlite3.Connection, span_key: int) -> dict:
    row = db.execute(
        "SELECT s.span_id, t.trace_id, t.alias"
        " FROM spans s JOIN traces t ON t.id=s.trace_key"
        " WHERE s.id=?",
        (span_key,),
    ).fetchone()
    if row is None:
        return {"span_id": None, "trace_id": None, "alias": None}
    return {
        "span_id": _hex(row["span_id"]),
        "trace_id": _hex(row["trace_id"]),
        "alias": _b64(row["alias"]),
    }


def _resource(db: sqlite3.Connection, resource_id: int | None) -> dict | None:
    if resource_id is None:
        return None
    row = db.execute(
        "SELECT a.version AS aos_version, s.version AS skills_version,"
        " t.value AS event_tag, m.value AS machine"
        " FROM resources r"
        " JOIN versions a ON a.id=r.aos_version_id"
        " JOIN versions s ON s.id=r.skills_version_id"
        " JOIN strings t ON t.id=r.event_tag_id"
        " LEFT JOIN strings m ON m.id=r.machine_id"
        " WHERE r.id=?",
        (resource_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "aos_version": row["aos_version"],
        "skills_version": row["skills_version"],
        "event_tag": row["event_tag"],
        "machine": row["machine"],
    }


def _context(db: sqlite3.Connection, context_id: int | None) -> dict | None:
    if context_id is None:
        return None
    row = db.execute(
        "SELECT p.value AS participant, ro.value AS role, sk.value AS skill,"
        " l.value AS lane, h.value AS harness,"
        " se.value AS session, wt.value AS worktree"
        " FROM contexts c"
        " LEFT JOIN strings p ON p.id=c.participant_id"
        " LEFT JOIN strings ro ON ro.id=c.role_id"
        " LEFT JOIN strings sk ON sk.id=c.skill_id"
        " LEFT JOIN strings l ON l.id=c.lane_id"
        " LEFT JOIN strings h ON h.id=c.harness_id"
        " LEFT JOIN strings se ON se.id=c.session_id"
        " LEFT JOIN strings wt ON wt.id=c.worktree_id"
        " WHERE c.id=?",
        (context_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "participant": row["participant"],
        "role": row["role"],
        "skill": row["skill"],
        "lane": row["lane"],
        "harness": row["harness"],
        "session": row["session"],
        "worktree": row["worktree"],
    }


# -- value formatters ---------------------------------------------------------


def _hex(blob: bytes | None) -> str | None:
    return blob.hex() if blob is not None else None


def _b64(blob: bytes | None) -> str | None:
    if blob is None:
        return None
    return base64.urlsafe_b64encode(blob).rstrip(b"=").decode()


def _str(db: sqlite3.Connection, str_id: int | None) -> str | None:
    if str_id is None:
        return None
    row = db.execute("SELECT value FROM strings WHERE id=?", (str_id,)).fetchone()
    return row["value"] if row else None


def _attrs(raw: str | None) -> dict | None:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None

"""Local-only trace inspection. Never create a store or invoke a provider."""

import base64
import json
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

from aos.native.accounts import directories


def location(root):
    return Path(directories(root)[1]) / "aos"


@contextmanager
def reader(directory):
    path = directory / "events.sqlite"
    for entry, check in ((directory, stat.S_ISDIR), (path, stat.S_ISREG)):
        info = entry.lstat()
        if (
            not check(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("Expected a private local events store")
    with closing(
        sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.01)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def metadata(db):
    return dict(db.execute("SELECT k,v FROM meta"))


def source(directory):
    try:
        with reader(directory) as db:
            return metadata(db)["source"]
    except (KeyError, OSError, ValueError, sqlite3.Error):
        return None


def status(root):
    directory = location(root)
    report = {"path": str(directory / "events.sqlite"), "coverage": "unavailable"}
    try:
        with reader(directory) as db:
            meta = metadata(db)
            row = db.execute("""SELECT count(*) AS traces,min(started_us) AS oldest_us,
               max(started_us) AS latest_us,count(*)-count(duration_us) AS unfinished FROM traces""").fetchone()
            report.update(
                dict(row),
                source=meta["source"],
                generation=meta["generation"],
                coverage="local",
                lost_records=int(meta.get("lost_records", 0)),
                floor=int(meta["floor"]),
            )
    except (KeyError, OSError, ValueError, sqlite3.Error):
        report["next"] = "Check the local store format, permissions and availability."
    return report


def detail(root, alias, logs=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]{8}", alias):
        raise ValueError("Use the eight-character trace alias")
    directory = location(root)
    with reader(directory) as db:
        row = db.execute(
            """SELECT t.id,lower(hex(t.trace_id)) AS trace_id,o.value AS operation,
            t.started_us,t.duration_us,t.exit_code,a.version AS aos_version,s.version AS skills_version,
            tag.value AS event_tag FROM traces t JOIN strings o ON o.id=t.operation_id
            JOIN resources r ON r.id=t.resource_id JOIN versions a ON a.id=r.aos_version_id
            JOIN versions s ON s.id=r.skills_version_id JOIN strings tag ON tag.id=r.event_tag_id
            WHERE t.alias=?""",
            (base64.urlsafe_b64decode(alias),),
        ).fetchone()
        if row is None:
            raise ValueError("Trace unavailable in this clone or outside retention")
        data = dict(row)
        key = data.pop("id")
        data.update(alias=alias, source=metadata(db)["source"])
        data["work"] = [
            dict(r)
            for r in db.execute(
                "SELECT work_type,number,relationship FROM trace_work WHERE trace_key=?",
                (key,),
            )
        ]
        spans = {}
        for record in db.execute(
            """SELECT s.id,s.span_id,s.parent_span_id,o.value AS operation,
              s.started_us,s.duration_us,s.status,s.outcome,s.attributes
              FROM spans s JOIN strings o ON o.id=s.operation_id WHERE s.trace_key=?
              ORDER BY s.started_us,s.id""",
            (key,),
        ):
            span = dict(record)
            spans[span.pop("id")] = span
            for name in ("span_id", "parent_span_id"):
                if span[name]:
                    span[name] = span[name].hex()
            span.update(attributes=json.loads(span["attributes"] or "{}"), events=[])
        for record in db.execute(
            """SELECT e.id,e.span_key,e.at_us,n.value AS name,e.severity,e.attributes
              FROM events e JOIN spans s ON s.id=e.span_key JOIN strings n ON n.id=e.type_id
              WHERE s.trace_key=? ORDER BY e.at_us,e.id""",
            (key,),
        ):
            event = dict(record)
            event["attributes"] = json.loads(event["attributes"] or "{}")
            spans[event.pop("span_key")]["events"].append(event)
        data["spans"] = list(spans.values())
        if logs:
            _logs(directory, db, key, data, spans)
        return data


def _logs(directory, db, key, data, spans):
    from .segments import read

    for ref in db.execute(
        """SELECT l.* FROM log_refs l JOIN spans s ON s.id=l.span_key
                             WHERE s.trace_key=? ORDER BY l.id""",
        (key,),
    ):
        span = spans[ref["span_key"]]
        record = None
        try:
            raw = read(directory, ref["segment"], ref["offset"], ref["length"])
            parsed = json.loads(raw) if raw else None
            if (
                isinstance(parsed, dict)
                and parsed.get("trace_id") == data["trace_id"]
                and parsed.get("span_id") == span["span_id"]
            ):
                record = parsed
        except (OSError, ValueError):
            pass
        span.setdefault("logs", []).append(record or {"unavailable": True})

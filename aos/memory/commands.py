"""Bound workspace operations. No new seat bindings or inbox delivery."""

import sqlite3
from collections import Counter
import sys
import time
from datetime import datetime, UTC
from pathlib import Path

import aos
from aos.core import Failure, views
from aos.docs import reader
from aos.docs.roots import Roots
from . import files
from .workspaces import bound, relevant, scopes, track


def utc(value):
    stamp = datetime.fromisoformat(value)
    if not stamp.tzinfo or stamp.utcoffset().total_seconds():
        raise ValueError("Use UTC timestamps")
    return stamp.timestamp()


def mutate(host, token, row, opts, instance, flags):
    store = host.store
    folder = files.workspace(store.root, token.seat)
    body = ""
    if not opts.delete:
        limit = min(files.MAX, host.layers["project"]["file_limit"])
        if opts.body_file == "-":
            data = sys.stdin.buffer.read(limit + 1)
        else:
            data = files.load(Path(opts.body_file).absolute())
        if len(data) > limit or b"\0" in data:
            raise Failure("USAGE", message="Invalid or oversized memory body")
        body = data.decode()
    with files.locked(folder):
        token.check(store.db)
        path, staged, meta, operation, rev = files.prepare(
            folder, opts, row, scopes(store.db, token.seat), instance,
            host.registry.providers["harness"], body)
        applied = False

        def commit(tx):
            nonlocal applied
            token.check(tx.db)
            tx.token = token
            # Store can retry a rolled-back transaction after a budget miss.
            if not applied:
                if staged:
                    staged.replace(path)
                else:
                    path.unlink()
                applied = True
            event = tx.event("memory." + operation, meta["id"], memory_type=meta["type"], revision=rev)
            tx.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (time.time(), token.seat))

            return event["recorded_at"]

        try:
            # A crash after rename can leave a valid file with no history row.
            recorded = store.write(commit, actor=token.seat, operator=flags.get("operator", False))
        except Failure as exc:
            if applied:
                exc.details["next"] = (
                    "The memory file changed, but its history record can be missing. "
                    "Do not repeat the command. Check the note with aos memory list"
                )
            raise
        finally:
            if staged:
                staged.unlink(missing_ok=True)
        track(operation, token.seat, id=meta["id"], revision=rev, type=meta["type"], recorded_at=recorded)
        result = dict(id=meta["id"], revision=rev, operation=operation, path=f"aos memory read {opts.name}" if aos.remote else str(path))
        try:
            files.index(folder)
        except files.BAD:
            result["warning"] = "Index refresh failed. Retry seat start."
    return result if flags.get("structured") else " · ".join(result.values())


def collect(store, seat=None):
    notes, warnings = [], []
    folders = (store.root / "workspaces").glob("s*") if not seat else [store.root / "workspaces" / seat]
    for path in folders:
        try:
            folder = files.workspace(store.root, path.name)
            rows, issues = files.notes(folder)
            notes.extend(rows)
            warnings.extend(issues)
        except files.BAD:
            warnings.append(f"Workspace unavailable: {path.name}")
    notes.sort(key=lambda r: (r["modified"], r["id"]), reverse=True)
    return notes, warnings


def session(host, row, opts):
    db = host.store.db
    start = opts.since if opts.since is not None else row["started"]
    end = opts.until if opts.until is not None else time.time()
    if start >= end:
        raise Failure("USAGE", message="Use --since before --until")
    selected = relevant(row["role"], scopes(db, row["id"], (start, end)), host.layers["project"]["routing"])
    notes, warnings = collect(host.store, None if selected else row["id"])
    notes = [r for r in notes if r["type"] == "learning" and start <= utc(r["modified"]) < end
             and (r["seat"] == row["id"] or selected.intersection(r["scopes"]))]
    since, until = [datetime.fromtimestamp(t, UTC).isoformat() for t in (start, end)]
    lines = [f"Session {row['alias']} · {since} to {until}", *sorted(selected)]
    lines.extend(f"Assignment {a} · {status}" for a, status in db.execute(
        """SELECT assignment,status FROM assignment_changes WHERE (claimant=? OR previous=?)
           AND at>=? AND at<? ORDER BY at DESC LIMIT 50""",
        (row["id"], row["id"], start, end)))
    lines.extend(f"Directive d{r['number']} · {r['kind']}" for r in views.controls(db, row["id"]))
    from aos.observe.reader import page
    try:
        events = page(host.store.root, limit=256, seat=row["id"], since=start, until=end)["events"]
        counts = Counter(e["type"] for e in events if e["recorded_at"] < end)
        lines.extend(f"{kind} · {count}" for kind, count in sorted(counts.items()))
        if len(events) == 256:
            warnings.append("Partial history · first 256 events")
    except (ValueError, OSError, sqlite3.Error):
        warnings.append("History unavailable")
    lines.append("Learnings · retained files only. Deleted or expired notes may be absent.")
    return notes, warnings, lines


def inspect(host, path, opts, row, structured):
    store = host.store
    lines = []
    resume = getattr(opts, "resume", None)
    if resume is not None and (resume < 1 or not opts.name or opts.offset):
        raise Failure("USAGE", message="Use --resume LINE with a named memory and no offset")
    if opts.offset < 0:
        raise Failure("USAGE", message="Expected nonnegative offset")
    if path == "report session":
        notes, warnings, lines = session(host, row, opts)
    else:
        seat = row["id"] if row else None
        if opts.seat:
            match = store.db.execute("SELECT id FROM seats WHERE alias=? OR id=?", (opts.seat, opts.seat)).fetchone()
            if not match:
                raise Failure("USAGE", message="Unknown seat")
            seat = match[0]
        notes, warnings = collect(store, seat)
        if opts.type:
            notes = [r for r in notes if r["type"] == opts.type]
        if getattr(opts, "name", None):
            notes = [r for r in notes if r["name"] == opts.name.removesuffix(".md")]
            if len(notes) != 1:
                raise Failure("USAGE", message="Missing or ambiguous memory. Use memory list --seat.")
    page = notes[opts.offset:opts.offset+32]
    action = "learning_summary" if path == "report session" else "list"
    more = opts.offset + len(page) < len(notes)
    blocks, evidence = [], []
    for i, item in enumerate(page):
        seat, name = item["seat"], item["name"]
        helper = f"aos memory read --seat {seat} {name}"
        lines.append(f"{item['id']} · {item['revision']} · {item['type']} · {item['modified']} · "
                     f"{', '.join(item['scopes'])} · {item['description']} · {helper}")
        if path == "memory read" and (opts.name or opts.type):
            action = "read"
            root = Roots.current()
            root.workspace = files.workspace(store.root, seat)
            data, failed, facts = reader.read(root, ["workspace:memory/" + name + ".md"], 3, 25000,
                                              resume=(1, resume) if resume else None)
            if mark := data.get("truncated"):
                line = mark.pop("resume").split(":")[1]
                mark["next"] = f"{helper} --resume {line}"
            blocks.append(data)
            if mark:
                lines.append(reader.render(dict(data, truncated=None), 25000))
                lines.append("TRUNCATED · " + mark["next"])
            else:
                lines.append(reader.render(data, 25000))
            evidence.extend(facts)
            if failed:
                warnings.append("Partial memory read")
            if sum(map(len, lines)) >= 25000:
                page = page[:i+1]
                more = opts.offset + len(page) < len(notes)
                break
    if more:
        lines.append(f"Continue with --offset {opts.offset + len(page)}")
    lines.extend(warnings[:10])
    if evidence:
        record(evidence)
    else:
        track(action, row["id"] if row else None, count=len(page))
    if structured:
        return dict(lines=lines, entries=page, blocks=blocks, warnings=warnings[:10],
                    next_offset=opts.offset+len(page) if more else None)
    return "\n".join(lines) or "No memories."


def record(facts):
    measured = []
    for fact in facts:
        if "workspace" not in fact:
            continue
        measured.append({k: fact[k] for k in ("workspace", "memory_id", "memory_type", "revision",
                        "ranges", "emitted_bytes", "truncated", "error", "sel") if k in fact})
    if measured:
        track("read", measured[0]["workspace"], reads=measured)


def execute(host, path, opts, instance, flags):
    if not host.layers["runtime"].get("memory", {}).get("enabled"):
        raise Failure("UNAVAILABLE", message="Enable runtime memory.enabled first.")
    try:
        token = row = None
        if not (getattr(opts, "scope", None) or getattr(opts, "seat", None)):
            token, row = bound(host.store, instance)
            if aos.trace:
                aos.trace.seat = row["id"]
                aos.trace.select(row["role"])
        if path in ("memory write", "memory delete"):
            if flags.get("dry_run"):
                return {"preview": True}, []
            return mutate(host, token, row, opts, instance, flags), []
        return inspect(host, path, opts, row, flags.get("structured")), []
    except BlockingIOError as exc:
        raise Failure("CONFLICT", message="Workspace busy. Retry.") from exc
    except files.BAD as exc:
        raise Failure("USAGE", message="Check workspace, note format, description and input file.") from exc

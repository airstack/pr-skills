"""Seat-scoped startup, discovery and conservative local cleanup."""

import json
import os
import shutil
import time

import aos
from aos.core import Failure, location, seats, uid, waits
from . import files


def bound(store, instance):
    token = seats.previous(store.db, instance)
    if token:
        return token, token.check(store.db)
    row = seats.child_parent(store.db, instance)
    if row:
        return seats.Token(row["id"], row["execution"], row["generation"]), row
    raise Failure("USAGE", message="No active seat workspace. Run aos seat start <role>.")


def scopes(db, seat, window=None):
    rows = db.execute("""SELECT board,lane,NULL FROM memberships WHERE seat=?
        UNION SELECT a.board,a.lane,x.topic FROM assignments a
        LEFT JOIN assignment_scopes x ON x.assignment=a.id WHERE claimant=? AND status='claimed'""",
                      (seat, seat))
    values = set()
    if window:
        # Replay claimed intervals, including assignments since released or
        # completed. A later transfer does not erase earlier responsibility.
        start, end = window
        rows = db.execute("""
            WITH changes AS (
                SELECT assignment, at, status, claimant,
                       lead(at) OVER (PARTITION BY assignment ORDER BY at, rowid) AS ended
                FROM assignment_changes
            )
            SELECT board, lane, NULL FROM memberships WHERE seat=?
            UNION SELECT a.board,a.lane,x.topic FROM changes c
            JOIN assignments a ON a.id=c.assignment
            LEFT JOIN assignment_scopes x ON x.assignment=a.id
            WHERE c.claimant=? AND c.status='claimed' AND c.at<?
            AND (c.ended IS NULL OR c.ended>?)""", (seat, seat, end, start))
    for board, lane, topic in rows:
        key = "board:" + board
        values.add(key)
        if lane:
            values.add(key + "/lane:" + lane)
        if topic and topic.startswith(("pr:", "issue:")):
            values.add(topic)
    return sorted(values)


def relevant(role, values, routing):
    if role == routing["board"]:
        return {s for s in values if s.startswith("board:") and "/lane:" not in s}
    if role == routing["lane"]:
        return {s for s in values if "/lane:" in s}
    if role == routing["assignment"]:
        return {s for s in values if s.startswith(("issue:", "pr:"))}
    return set()


def previous(store, row, values, routing):
    keys = relevant(row["role"], values, routing)
    owner = row["role"] == routing["assignment"]
    if not keys or (not owner and len(keys) != 1):
        return []
    matches = store.db.execute("""SELECT id,alias,retired,started FROM seats
        WHERE role=? AND number<? ORDER BY number DESC LIMIT 128""", (row["role"], row["number"]))
    mounts = location.mounts()
    prior = set()
    if owner:
        # Owners often claim after startup, so the workspace descriptor
        # alone cannot identify earlier owners of the same PR or issue.
        topics = ",".join("?" for _ in keys)
        prior = {r[0] for r in store.db.execute(f"""
            SELECT DISTINCT c.claimant FROM assignment_changes c
            JOIN assignment_scopes x ON x.assignment=c.assignment
            WHERE c.status='claimed' AND x.topic IN ({topics})""", tuple(keys))}
    lines = []
    for seat, alias, retired, started in matches:
        try:
            folder = files.workspace(store.root, seat, mounts=mounts)
            info = json.loads(files.load(folder / ".seat.json"))
            if seat not in prior and not keys.intersection(info["scopes"]):
                continue
        except files.BAD:
            continue
        state = "retired" if retired else "possibly live"
        lines.append(f"Earlier {row['role']} ({state}, {int((time.time()-started)/3600)}h)"
                     f" · aos memory list --seat {alias}")
        break
    if row["role"] == routing["board"]:
        path = store.root / "handoffs"
        if path.is_dir() and path.resolve() == path:
            board = next(iter(keys)).removeprefix("board:")
            for note in sorted(path.glob(f"board-{board}-*.md"), reverse=True):
                if note.is_file() and not note.is_symlink():
                    lines.append("Handoff · ask the director via aos inbox" if aos.remote else f"Handoff: {note}")
                    break
    return lines


def startup(host, instance):
    store = host.store
    token, row = bound(store, instance)
    folder = files.workspace(store.root, row["id"], True)
    with files.locked(folder):
        token.check(store.db)
        values = scopes(store.db, row["id"])
        descriptor = folder / ".seat.json"
        old = json.loads(files.load(descriptor))["scopes"] if descriptor.exists() else []
        info = dict(seat=row["id"], role=row["role"], project=store.project, scopes=sorted(set(values + old)))
        files.publish(folder / ".seat.json", json.dumps(info).encode())
        lines, warnings = files.index(folder)
    hints = previous(store, row, values, host.layers["project"]["routing"])
    header = ["aos memory list" if aos.remote else f"Workspace: {folder}/", *hints, lines[0]]
    shown = 0
    for line in lines[1:]:
        if len(("\n".join(header) + line).encode()) > 3900:
            break
        header.append(line)
        shown += 1
    if shown < len(lines) - 1 or warnings:
        header.append(f"{len(lines)-1-shown} omitted, {len(warnings)} invalid · aos memory list")
    track("index", row["id"], count=shown)
    return "\n".join(header)


def track(action, seat, **info):
    if aos.trace and aos.trace.mode != "dry-run":
        aos.trace.memory = dict(version=1, action=action, seat=seat, **info)


def inactive(db, seat, cutoff, machine):
    row = db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    if not row or row["last_seen"] >= cutoff:
        return False
    if row["retired"] is not None:
        return row["retired"] < cutoff
    state = waits.reachability(row, 60, machine)
    if state not in ("dormant", "archived", "missing"):
        return False
    # Missing threads are never polled again. Other polls back off to 600s.
    if row["thread"] and state != "missing" and (row["refreshed_at"] or 0) < time.time() - 900:
        return False
    if db.execute("""SELECT 1 FROM assignments WHERE claimant=? AND status='claimed'
        UNION ALL SELECT 1 FROM obligations WHERE seat=? AND needs_response=1
        AND closed IS NULL AND expires>? UNION ALL SELECT 1 FROM seats
        WHERE parent=? AND retired IS NULL LIMIT 1""", (seat, seat, time.time(), seat)).fetchone():
        return False
    return True


def eligible(db, seat, folder, cutoff, machine):
    if not inactive(db, seat, cutoff, machine):
        return False
    return all(p.lstat().st_mtime < cutoff for p in (folder, *folder.rglob("*")))


def sweep(root, db, machine, days, *, store=None):
    cutoff = time.time() - 86400 * days
    count = 0
    base = root / "workspaces"
    mounts = location.mounts()
    try:
        location.private(base, mounts)
    except (OSError, ValueError):
        return 0
    if store:
        for path in base.glob(".prune-*"):
            if not files.SEAT.fullmatch("s" + path.name.removeprefix(".prune-")):
                continue
            try:
                location.private(path, mounts)
                with files.locked(path, timeout=0):
                    shutil.rmtree(path)
            except (OSError, ValueError):
                continue
    for path in base.glob("s*"):
        try:
            folder = files.workspace(root, path.name, mounts=mounts)
            with files.locked(folder, timeout=0):
                if not eligible(db, path.name, folder, cutoff, machine):
                    continue
                if store:
                    target = folder.with_name(".prune-" + uid())
                    moved = False

                    def prune(tx):
                        nonlocal moved
                        if not moved and inactive(tx.db, path.name, cutoff, machine):
                            os.rename(folder, target)
                            moved = True
                        return moved

                    if not store.write(prune):
                        continue
                    shutil.rmtree(target)
                count += 1
        except (OSError, ValueError, Failure):
            continue
    return count

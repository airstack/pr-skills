"""Shadow evidence: one bounded, private sample for each occurrence of a reason, for parity review.

A sample keeps the receiving role, source, class, delivery mode and collector times. It never keeps a seat,
subject, revision, token or text. The collector observes when work appears, when it becomes eligible, when an
enabled seat takes and acknowledges it, and when the source clears it. The existing waits leave no record
here: their wake time is always unknown. A source can clear without a seat acting.
It never shows when the seat woke. A shadow sample is a hypothetical wake, never a delivery.
"""

from __future__ import annotations

import statistics

import aos_binding as binding
import aos_watch_store as store

KEEP_S = 7 * 86400
MAX_ROWS = 20000
LATE_S = 1800
# Sources that keep a reason open until the source itself changes, not until the seat acts. Without delivery
# such a reason shows nothing the seat still has to do.
NOTICE_ONLY = ("pr", "classification", "review")
SUPERVISION = ("stall", "quiet")
UNKNOWN = "UNKNOWN|existing-wait-wake|source-change-time|shadow-delivery"

TABLE = """CREATE TABLE IF NOT EXISTS sample(id INTEGER PRIMARY KEY AUTOINCREMENT, reason INTEGER NOT NULL,
 role TEXT NOT NULL, source TEXT NOT NULL, class TEXT NOT NULL, mode TEXT NOT NULL, seen REAL NOT NULL,
 eligible REAL, waiter INTEGER NOT NULL DEFAULT 0, delivered REAL, acked REAL, closed REAL, outcome TEXT,
 repeat INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS open_sample ON sample(reason, closed);"""


def ensure(db) -> None:
    for sql in TABLE.split(";"):
        if sql.strip():
            db.execute(sql)


def role(data, seat_id) -> str:
    return (data["seats"].get(seat_id) or {}).get("skill") or ("operator" if seat_id == "operator" else "gone")


def mode_of(data, seat_id) -> str:
    return "enabled" if ((store.section(data) or {}).get("subscriptions") or {}).get(seat_id) else "shadow"


def repeated(db, r) -> bool:
    """A reason that opens again after it ended is a repeat wake for the same revision."""
    return (
        db.execute(
            "SELECT 1 FROM reason WHERE seat=? AND source=? AND subject=? AND revision=? AND id<? LIMIT 1",
            (r["seat"], r["source"], r["subject"], r["revision"], r["id"]),
        ).fetchone()
        is not None
    )


def open_sample(data, db, r, mode, seen, *, repeat, eligible=None, waiter=0):
    db.execute(
        "INSERT INTO sample(reason,role,source,class,mode,seen,eligible,waiter,repeat) VALUES(?,?,?,?,?,?,?,?,?)",
        (r["id"], role(data, r["seat"]), r["source"], r["class"], mode, seen, eligible, waiter, int(repeat)),
    )
    return db.execute("SELECT * FROM sample WHERE reason=? AND closed IS NULL", (r["id"],)).fetchone()


def split(data, db, s, r, at, mode):
    """End one open sample at a subscription change and continue the same occurrence in the new mode.

    The first part keeps only what happened before the change. The second part is the same work, never a
    repeat. It stays eligible from the change when the first part was eligible."""
    at = max(at, s["seen"])
    db.execute(
        "UPDATE sample SET closed=?, outcome='switched', delivered=COALESCE(delivered,?) WHERE id=?",
        (at, delivered(db, r["id"], s["seen"], at), s["id"]),
    )
    eligible = at if s["eligible"] is not None else None
    return open_sample(data, db, r, mode, at, repeat=False, eligible=eligible, waiter=s["waiter"])


def switch(data, db, now, seat_id, mode) -> None:
    """Hook for a subscription change of one seat. Call it before the change, under the fleet lock and the
    watch database. Every open occurrence of the seat gets a sample in its old mode, then moves to `mode`.
    So a delivery and an ack between two collector passes count in the mode they happened in."""
    ensure(db)
    old = mode_of(data, seat_id)
    for r in db.execute(
        "SELECT * FROM reason WHERE seat=? AND state IN ('pending','delivered') ORDER BY id", (seat_id,)
    ).fetchall():
        s = db.execute("SELECT * FROM sample WHERE reason=? AND closed IS NULL", (r["id"],)).fetchone()
        if s is None:
            s = open_sample(data, db, r, old, r["created"], repeat=repeated(db, r))
        if s["mode"] != mode:
            split(data, db, s, r, now, mode)


def record(data, db, now, snap, eligible) -> None:
    """Advance samples from the reason table. Caller holds the fleet lock and the watch database."""
    ensure(db)
    subs = (store.section(data) or {}).get("subscriptions") or {}
    reasons = {r["id"]: r for r in db.execute("SELECT * FROM reason WHERE state IN ('pending','delivered')")}
    open_ = {r["reason"]: r for r in db.execute("SELECT * FROM sample WHERE closed IS NULL")}
    # Close samples whose reason ended. A pruned reason ends as unknown.
    for rid, s in open_.items():
        if rid in reasons:
            continue
        r = db.execute("SELECT state,changed FROM reason WHERE id=?", (rid,)).fetchone()
        outcome = r["state"] if r else "pruned"
        at = r["changed"] if r else now
        acked = at if outcome == "acked" else None
        db.execute(
            "UPDATE sample SET closed=?, outcome=?, acked=COALESCE(acked,?), delivered=COALESCE(delivered,?)"
            " WHERE id=?",
            (at, outcome, acked, delivered(db, rid, s["seen"]), s["id"]),
        )
    for rid, r in reasons.items():
        s = open_.get(rid)
        sub = subs.get(r["seat"])
        mode = "enabled" if sub else "shadow"
        if s is None:
            s = open_sample(data, db, r, mode, r["created"], repeat=repeated(db, r))
        elif s["mode"] != mode:
            # A change that bypassed the hook. An enabled part starts at the subscription, else now.
            at = max(sub.get("since") or now, s["seen"]) if sub else now
            s = split(data, db, s, r, min(at, now), mode)
        if s["eligible"] is None and eligible(data, r, snap.fleet_paused or r["seat"] in snap.paused, snap.held):
            run = binding.active(data["seats"].get(r["seat"]) or {}) if r["seat"] in data["seats"] else None
            waiter = bool(run and store.verified_waiter(data, db, r["seat"], run["id"]) in ("self", "parent"))
            db.execute("UPDATE sample SET eligible=?, waiter=? WHERE id=?", (now, int(waiter), s["id"]))
        if r["state"] == "delivered" and s["delivered"] is None:
            db.execute("UPDATE sample SET delivered=? WHERE id=?", (delivered(db, rid, s["seen"]), s["id"]))
    prune(db, now)


def delivered(db, rid, seen, until=None):
    """When a wait first returned this occurrence to its seat in [seen, until], or None. Forwarded-only
    batches never count."""
    sql = (
        "SELECT MIN(batch.delivered) FROM member JOIN batch ON batch.id=member.batch"
        " WHERE member.reason=? AND batch.delivered >= ?"
    )
    args = [rid, seen]
    if until is not None:
        sql += " AND batch.delivered <= ?"
        args.append(until)
    return db.execute(sql, args).fetchone()[0]


def prune(db, now) -> None:
    """At most hourly: drop closed samples after a week, then the oldest closed ones above the row cap."""
    if now - (store.flag(db, "metrics_pruned") or 0) < 3600:
        return
    store.set_flag(db, "metrics_pruned", now)
    db.execute("DELETE FROM sample WHERE closed IS NOT NULL AND closed < ?", (now - KEEP_S,))
    extra = db.execute("SELECT COUNT(*) FROM sample").fetchone()[0] - MAX_ROWS
    if extra > 0:
        db.execute(
            "DELETE FROM sample WHERE id IN (SELECT id FROM sample WHERE closed IS NOT NULL ORDER BY id LIMIT ?)",
            (extra,),
        )
        store.set_flag(db, "metrics_truncated", True)


# --- the report -----------------------------------------------------------


def pct(values, q):
    if not values:
        return "-"
    values = sorted(values)
    if len(values) == 1:
        return int(values[0])
    return int(statistics.quantiles(values, n=100, method="inclusive")[q - 1])


def report(db, now, window_s) -> list[str]:
    """Compact lines by role and delivery mode. Unobserved quantities are `-` or named in UNKNOWN."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sample'").fetchone():
        return ["REPORT|samples=0|state=none", UNKNOWN]
    rows = [dict(r) for r in db.execute("SELECT * FROM sample WHERE seen >= ? ORDER BY id", (now - window_s,))]
    truncated = int(bool(store.flag(db, "metrics_truncated")))
    out = [f"REPORT|window_h={window_s / 3600:g}|samples={len(rows)}|truncated={truncated}"]
    groups = {}
    alerts = {k: 0 for k in SUPERVISION}
    for r in rows:
        if r["source"] in SUPERVISION:
            alerts[r["source"]] += 1
            continue
        groups.setdefault((r["role"], r["mode"]), []).append(r)
    for (name, mode), rs in sorted(groups.items()):
        elig = [r for r in rs if r["eligible"] is not None]
        held = sum(1 for r in elig if r["eligible"] > r["seen"])
        open_ = [r for r in rs if r["closed"] is None]
        repeat = sum(r["repeat"] for r in rs)
        switched = sum(1 for r in rs if r["outcome"] == "switched")
        common = (
            f"ROLE|{name}|mode={mode}|seen={len(rs)}|eligible={len(elig)}|held={held}|repeat={repeat}"
            f"|switched={switched}|open={len(open_)}"
        )
        if mode == "shadow":
            cleared = [r["closed"] - r["eligible"] for r in elig if r["outcome"] == "retired"]
            notices = sum(r["source"] in NOTICE_ONLY for r in open_)
            late = sum(
                r["source"] not in NOTICE_ONLY and r["eligible"] is not None and now - r["eligible"] >= LATE_S
                for r in open_
            )
            superseded = sum(1 for r in rs if r["outcome"] == "superseded")
            out.append(
                f"{common}|open_notices={notices}|late={late}|cleared={len(cleared)}|superseded={superseded}"
                f"|clear_p50_s={pct(cleared, 50)}|clear_p90_s={pct(cleared, 90)}|wake=hypothetical"
            )
            continue
        # Every actual delivery counts. Wake time needs a known eligible time.
        sent = sum(1 for r in rs if r["delivered"] is not None)
        wake = [r["delivered"] - r["eligible"] for r in elig if r["delivered"] is not None]
        ack = [r["acked"] - r["delivered"] for r in rs if r["acked"] is not None and r["delivered"] is not None]
        missed = sum(
            1
            for r in elig
            if r["waiter"]
            and ((r["delivered"] if r["delivered"] is not None else (r["closed"] or now)) - r["eligible"])
            > store.GRACE_S
        )
        out.append(
            f"{common}|delivered={sent}|acked={len(ack)}|missed={missed}"
            f"|wake_p50_s={pct(wake, 50)}|wake_p90_s={pct(wake, 90)}|ack_p50_s={pct(ack, 50)}"
        )
    out.append("ALERTS|" + "|".join(f"{k}={v}" for k, v in alerts.items()))
    out.append(UNKNOWN)
    return out

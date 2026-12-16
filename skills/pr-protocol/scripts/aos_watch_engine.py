"""Watch engine: publish reasons, supervise stalls and quiet periods, deliver batches and run the collector.

Every function that takes `db` runs under the fleet lock with the watch database open. The collector reads
the forge outside both locks and rechecks its generation before it publishes.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import aos_binding as binding
import aos_mail_store as mail
import aos_receivers as receivers
import aos_state as state
import aos_watch_metrics as metrics
import aos_watch_sources as sources
import aos_watch_store as store

LOCAL_S = 5
SWEEP_S = 60
STALL_S = 1800
MAX_INTERVAL_S = 86400
KEEP_S = 7 * 86400
READ_LATE_S = 150  # A forge read past this bound is stalled: four 30-second requests and slack.
LOCAL_LATE_S = 30  # No heartbeat while the local pass is this late.
FORGE_SOURCES = ("board", "pr")
LOCAL_SOURCES = ("control", "inbox", "review", "classification", "decision", "landing", "board", "pr")
ROOTS = ("pr-director", "pr-coordinator", "pr-work-on-issue")
HANDOFFS = "handoffs"
# Room every wait keeps for child forwards, so a full own batch never starves them.
FORWARD_SLOTS = 8


class Clock:
    real = True

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


def board_home() -> Path:
    return Path(os.environ.get("AOS_BOARD_HOME") or state.path().parent)


# --- the handoff seam -----------------------------------------------------


def handoff_open(data, sid) -> bool:
    """True while an open single-seat handoff holds this seat or an ancestor. The handoff feature owns the
    record and its open phases. Complete and aborted handoffs hold nothing."""
    import aos_handoff

    seats = data["seats"]
    seen = set()
    while sid and sid not in seen:
        seen.add(sid)
        if (data.get(HANDOFFS, {}).get(sid) or {}).get("phase") in aos_handoff.OPEN:
            return True
        sid = (seats.get(sid) or {}).get("parent")
    return False


def fence_for_handoff(data, db, now, seat_id, execution) -> dict:
    """The disable step of a handoff. Caller holds the fleet lock and the watch database. Fence delivery tokens
    of the old execution, drop its waiter and subscription, and keep every pending reason for the successor."""
    w = store.section(data) or {}
    sub = (w.get("subscriptions") or {}).get(seat_id)
    if sub and sub["execution"] == execution:
        metrics.switch(data, db, now, seat_id, "shadow")
        w["subscriptions"].pop(seat_id)
        w["epochs"] = w.get("epochs", 0) + 1
    fenced = store.fence_seat(data, db, now, seat_id, execution, "fenced")
    pending = len(store.open_reasons(db, seat=seat_id))
    return dict(fenced=fenced, pending=pending, subscribed=bool(sub))


def inventory(db, seat_id) -> dict:
    """Waits, open batches and pending reasons of one seat, for a handoff inventory. IDs and counts only."""
    batches = [
        dict(r) for r in db.execute("SELECT token,execution,state FROM batch WHERE seat=? AND state='open'", (seat_id,))
    ]
    waits = [dict(r) for r in db.execute("SELECT execution,transport FROM waiter WHERE seat=?", (seat_id,))]
    return dict(batches=batches, waits=waits, pending=len(store.open_reasons(db, seat=seat_id)))


# --- publishing -----------------------------------------------------------


def directives(data, db, home):
    """Board reasons from stored directive evidence and verified lane acknowledgments. Evidence leaves only after
    every coordinator it targets has a verified mark at or past it."""
    rows, done = directive_rows(data, db, home)
    for subject in done:
        db.execute("DELETE FROM evidence WHERE source='directive' AND subject=?", (subject,))
    return rows


def directive_rows(data, db, home):
    """(reasons, finished evidence subjects). Read-only.

    A mark is verified when it is no newer than the newest board comment seen. After a complete snapshot, a
    missing or unverified mark asks the supervisor for one reconciliation per board. Directives stay in comment
    order."""
    rows, done = [], []
    coords = sources.coordinators(data)
    top = store.flag(db, "board-top") or 0
    seen = max(top, store.flag(db, "board-seen") or 0)
    marks = {}
    for seat in coords:
        mark = sources.lane_watermark(home, seat)
        marks[seat["id"]] = mark if mark is not None and mark <= seen else None
    supervisor = ((store.section(data) or {}).get("supervisor") or {}).get("seat") or chain_top(data)
    ordered = sorted(store.evidence(db, "directive").items(), key=lambda kv: kv[1]["id"])
    for subject, ev in ordered:
        targets = [seat for seat in coords if ev.get("lane") in (seat["lane"], "all")]
        for seat in targets:
            mark = marks[seat["id"]]
            if mark is not None and ev["id"] > mark:
                rows.append((seat["id"], f"directive:{subject}", ev["revision"], "directive", "normal"))
        if targets and all(marks[seat["id"]] is not None and ev["id"] <= marks[seat["id"]] for seat in targets):
            done.append(subject)
    board = store.flag(db, "board")
    for seat in coords:
        if marks[seat["id"]] is None and board and top:
            rows.append((supervisor, f"reconcile:{seat['id']}", str(board), "reconcile-directives", "reconcile"))
    return rows, done


def passive_pr(ev):
    """A clean open PR with no review activity needs no startup reconciliation."""
    return (
        ev.get("state") == "OPEN"
        and ev.get("ci") in (None, "PENDING", "EXPECTED", "SUCCESS")
        and ev.get("mergeable") != "CONFLICTING"
        and not ev.get("review")
        and ev.get("unresolved") == 0
        and not ev.get("acts")
        and not ev.get("ci_signoff")
    )


def pull_reasons(data, db, *, publish_baselines=False):
    rows = []
    previous = store.flag(db, "pr-baselines", {})
    baselines = {}
    merger, granted = sources.grant(data)
    outstanding = set(sources.outstanding_prs(data))
    for subject, ev in store.evidence(db, "pr").items():
        pr = int(subject)
        if pr not in outstanding:
            continue
        target = merger if merger and granted == pr else sources.owner_of(data, pr)
        if target and sources.live(data["seats"][target]):
            revision = store.digest(ev)
            # Remember a passive baseline only until the first transition. A return to the
            # original state after a change must still reach the receiver.
            if passive_pr(ev) and previous.get(subject, revision) == revision:
                baselines[subject] = revision
                continue
            baselines[subject] = None
            rows.append((target, f"pr:{pr}", revision, "pr-change", "normal"))
    if publish_baselines and baselines != previous:
        store.set_flag(db, "pr-baselines", baselines)
    return rows


def publish(data, db, now, snap, home, *, inbox_ok=True) -> None:
    snap.desired["board"] = directives(data, db, home)
    snap.desired["pr"] = pull_reasons(data, db, publish_baselines=True)
    live = {sid for sid, s in data["seats"].items() if sources.live(s)}
    for source in LOCAL_SOURCES:
        if source in ("control", "inbox") and not inbox_ok:
            continue  # A broken read never clears work.
        store.reconcile_source(db, now, source, snap.desired.get(source, []))
    # Reasons of a finished seat leave with the seat.
    for row in db.execute("SELECT DISTINCT seat FROM reason WHERE state IN ('pending','delivered')").fetchall():
        if row[0] not in live and row[0] != "operator":
            db.execute(
                "UPDATE reason SET state='retired', changed=? WHERE seat=? AND state IN ('pending','delivered')",
                (now, row[0]),
            )
    prune(db, now)
    fence_stale(data, db, now)


def fence_stale(data, db, now) -> None:
    """Tokens of an execution that is no longer active, or of an older subscription, are invalid. Their
    reasons return to pending. Waits registered by an ended execution go too."""
    for b in db.execute("SELECT id,seat,execution,subscription FROM batch WHERE state='open'").fetchall():
        seat = data["seats"].get(b["seat"])
        run = seat and binding.active(seat)
        sub = store.subscription(data, b["seat"], b["execution"])
        if not run or run["id"] != b["execution"] or not sub:
            store.fence_seat(data, db, now, b["seat"], b["execution"], "fenced")
        elif sub["epoch"] != b["subscription"]:
            store.close_batch(db, now, b["id"], "fenced")
    for w in db.execute("SELECT seat,execution FROM waiter").fetchall():
        seat = data["seats"].get(w["seat"])
        run = seat and binding.active(seat)
        if not run or run["id"] != w["execution"]:
            db.execute("DELETE FROM waiter WHERE seat=? AND execution=?", (w["seat"], w["execution"]))


def prune(db, now) -> None:
    """Drop closed history after a week, at most hourly. Keep receipts and anything an open batch holds."""
    if now - (store.flag(db, "pruned") or 0) < 3600:
        return
    store.set_flag(db, "pruned", now)
    old = now - KEEP_S
    closed = "SELECT id FROM batch WHERE state != 'open' AND COALESCE(acked, delivered, created) < ?"
    db.execute(f"DELETE FROM forward WHERE batch IN ({closed})", (old,))
    db.execute(f"DELETE FROM member WHERE batch IN ({closed})", (old,))
    db.execute("DELETE FROM batch WHERE state != 'open' AND COALESCE(acked, delivered, created) < ?", (old,))
    # Keep the latest row of a subject while it is acknowledged: its source still holds that revision, and the
    # row is what stops a redelivery. Cleared, retired and superseded rows carry no identity a return needs.
    db.execute(
        "DELETE FROM reason WHERE changed < ? AND state IN ('acked','superseded','retired','cleared')"
        " AND id NOT IN (SELECT reason FROM member) AND NOT (state='acked' AND id IN"
        " (SELECT MAX(id) FROM reason GROUP BY seat, source, subject))",
        (old,),
    )


# --- stalls and quiet periods ---------------------------------------------


def quiet_setting(data):
    q = (store.section(data) or {}).get("quiet") or {}
    return q if q.get("on") else None


def chain(data, sid):
    """Owner, scheduler, then director or the standalone operator. No repeats."""
    seats = data["seats"]
    out = ancestors(data, sid)
    root = (data.get("assignments", {}).get(sid) or {}).get("root")
    if root and root in seats and root not in out:
        out.append(root)
    director = next(
        (s["id"] for s in seats.values() if s["skill"] == "pr-director" and sources.live(s) and binding.active(s)), None
    )
    top = director if director and director != sid else "operator"
    if top not in out:
        out.append(top)
    return out


# Facts whose first sighting is itself a transition. A first PR head or lane mark is only a baseline.
FIRST_IS_PROGRESS = ("review", "decision", "effect", "completed")
SUPERVISION = ("stall", "quiet")


def facts(data, evidence, sid, seat, snap, home) -> dict:
    """Authoritative work facts of one seat: kind:key -> value digest. Never receipts, alerts or polls."""
    out = {}
    for kind, key, *value in snap.progress.get(sid, ()):
        out[f"{kind}:{key}"] = store.digest(value)
    for pr in (data.get("assignments", {}).get(sid) or {}).get("prs", ()):
        head = (evidence.get(str(pr)) or {}).get("head")
        if head:
            out[f"head:{pr}"] = store.digest(head)
    if home is not None and seat.get("skill") == "pr-coordinator" and seat.get("lane"):
        mark = sources.lane_watermark(home, seat)
        if mark is not None:
            out[f"lane:{seat['lane']}"] = store.digest(mark)
    return out


def progressed(old: dict, new: dict) -> bool:
    """A changed value, or a new fact that records a transition. A fact that disappears is never progress:
    pruning, a finished child leaving or a missing read must not restart a timer."""
    for key, value in new.items():
        if key in old:
            if old[key] != value:
                return True
        elif key.split(":", 1)[0] in FIRST_IS_PROGRESS:
            return True
    return False


def progress(data, db, now, snap, home, evidence) -> None:
    """Per seat: restart the timer only on actual task progress. Record fleet progress for quiet periods."""
    for sid, seat in data["seats"].items():
        if not sources.live(seat):
            db.execute("DELETE FROM progress WHERE seat=?", (sid,))
            db.execute("DELETE FROM stall WHERE seat=?", (sid,))
            continue
        new = facts(data, evidence, sid, seat, snap, home)
        row = db.execute("SELECT fingerprint FROM progress WHERE seat=?", (sid,)).fetchone()
        if row is None:
            db.execute("INSERT INTO progress VALUES(?,?,?)", (sid, json.dumps(new, sort_keys=True), now))
            continue
        try:
            old = json.loads(row[0])
        except ValueError:
            old = None
        if not isinstance(old, dict):
            # An older fingerprint: take the current facts as the baseline without counting progress.
            db.execute("UPDATE progress SET fingerprint=? WHERE seat=?", (json.dumps(new, sort_keys=True), sid))
            continue
        if old == new:
            continue
        db.execute("UPDATE progress SET fingerprint=? WHERE seat=?", (json.dumps(new, sort_keys=True), sid))
        if progressed(old, new):
            db.execute("UPDATE progress SET at=? WHERE seat=?", (now, sid))
            store.set_flag(db, "progressed", now)
            db.execute("DELETE FROM stall WHERE seat=?", (sid,))
            db.execute(
                "UPDATE reason SET state='retired', changed=? WHERE source='stall' AND subject=? AND state IN ('pending','delivered')",
                (now, f"seat:{sid}"),
            )


def waiting_on_others(data, evidence, a) -> bool:
    """Every PR of the assignment waits on landing, a reader or CI."""
    prs = list(a.get("prs", ()))
    if not prs:
        return False
    landing = data.get("landing", {})
    queued = {row.get("pr") for row in landing.get("queue", ())} | {(landing.get("lease") or {}).get("pr")}
    seats = data["seats"]
    for pr in prs:
        if pr in queued:
            continue
        plan = data.get("reviews", {}).get(str(pr)) or {}
        results = plan.get("results", {})
        roster = list(plan.get("readers", ())) + list(plan.get("cold", ()))
        if any(r.get("verdict") == "BLOCKS" for r in results.values()):
            return False
        if any(r not in results and r in seats and sources.live(seats[r]) for r in roster):
            continue
        ev = evidence.get(str(pr)) or {}
        if passive_pr(ev) and ev.get("ci") in ("PENDING", "EXPECTED"):
            continue
        return False
    return True


def runnable(data, db, sid, run, snap, evidence) -> str | None:
    """What the seat can do now without waiting on anyone: 'hint', 'assignment' or None.
    A pending hint counts only when delivery could reach the seat or the seat itself must clear its source.
    An unfinished assignment counts even after every hint about it was acknowledged."""
    subscribed = bool(store.subscription(data, sid, run["id"]))
    for r in db.execute(
        "SELECT * FROM reason WHERE seat=? AND state IN ('pending','delivered') ORDER BY id", (sid,)
    ).fetchall():
        if r["source"] in SUPERVISION or not eligible(data, r, False, snap.held):
            continue
        # Delivery recovery covers a missed PR notification. The assignment below decides
        # whether there is runnable work, even if the notification was already acknowledged.
        if r["source"] == "pr" and sid in data.get("assignments", {}):
            continue
        if subscribed or r["source"] not in metrics.NOTICE_ONLY:
            return "hint"
    a = data.get("assignments", {}).get(sid)
    if a and not a.get("frozen") and not waiting_on_others(data, evidence, a):
        return "assignment"
    return None


def supervise(data, db, now, snap, home=None) -> None:
    """One escalation per level for each stalled seat, and one director alert for a quiet fleet."""
    if snap.fleet_paused:
        store.set_flag(db, "paused", True)
        return
    if store.flag(db, "paused"):
        # Resume: rescan and start every timer again. Never count the pause as a stall.
        store.set_flag(db, "paused", False)
        db.execute("UPDATE progress SET at=?", (now,))
        db.execute("DELETE FROM stall")
        store.set_flag(db, "quiet", None)
        store.set_flag(db, "progressed", now)
    evidence = store.evidence(db, "pr")
    progress(data, db, now, snap, home, evidence)
    quiet = quiet_setting(data)
    interval = quiet["minutes"] * 60 if quiet else STALL_S
    active = False
    for sid, seat in data["seats"].items():
        run = binding.active(seat)
        work = None
        if (
            seat.get("status") == "active"
            and run
            and sid not in snap.paused
            and sid not in snap.blocked
            and not handoff_open(data, sid)
        ):
            work = runnable(data, db, sid, run, snap, evidence)
        if work:
            active = True
        if not work or store.verified_waiter(data, db, sid, run["id"]) in ("self", "parent"):
            # Excluded time never counts: the timer starts when the seat can work and no wait is recorded.
            db.execute("UPDATE progress SET at=? WHERE seat=?", (now, sid))
            db.execute("DELETE FROM stall WHERE seat=?", (sid,))
            continue
        at = db.execute("SELECT at FROM progress WHERE seat=?", (sid,)).fetchone()[0]
        targets = chain(data, sid)
        row = db.execute("SELECT * FROM stall WHERE seat=?", (sid,)).fetchone()
        if row is None:
            if now - at < interval:
                continue
            level, step = 0, interval
            db.execute("INSERT INTO stall VALUES(?,?,?,?,?)", (sid, at, 0, step, now + step))
        elif now >= row["next"]:
            level = min(row["level"] + 1, len(targets) - 1)
            step = row["interval"] if row["level"] + 1 < len(targets) else min(row["interval"] * 2, MAX_INTERVAL_S)
            db.execute("UPDATE stall SET level=?, interval=?, next=? WHERE seat=?", (level, step, now + step, sid))
        else:
            continue
        target = targets[level]
        store.observe(
            db,
            now,
            target,
            "stall",
            f"seat:{sid}",
            f"{int(row['since'] if row else at)}:{level}:{int(now)}",
            "stall",
            "safety",
            supersede=False,
        )
    if quiet and active:
        if store.flag(db, "idle"):
            # Work became runnable again. The quiet period starts now, not at the last progress.
            store.set_flag(db, "idle", False)
            store.set_flag(db, "progressed", now)
        quiet_alert(data, db, now, quiet)
    else:
        # Nothing runnable: paused, blocked, waiting or done. A quiet fleet with no work is not a stall.
        store.set_flag(db, "idle", True)
        store.set_flag(db, "quiet", None)


def quiet_alert(data, db, now, quiet) -> None:
    """Back off from the last fleet progress. Own alerts, receipts and acks never count as progress."""
    since = max(quiet.get("since", 0), store.flag(db, "progressed") or 0)
    state_ = store.flag(db, "quiet") or {}
    if state_.get("since") != since:
        state_ = dict(since=since, interval=quiet["minutes"] * 60, next=since + quiet["minutes"] * 60)
    if now < state_["next"]:
        store.set_flag(db, "quiet", state_)
        return
    top = chain_top(data)
    coalesced = db.execute(
        "SELECT 1 FROM reason WHERE seat=? AND source='stall' AND state IN ('pending','delivered')", (top,)
    ).fetchone()
    if not coalesced:
        store.observe(db, now, top, "quiet", "fleet", f"{int(since)}:{int(now)}", "quiet", "safety", supersede=False)
    state_["interval"] = min(state_["interval"] * 2, MAX_INTERVAL_S)
    state_["next"] = now + state_["interval"]
    store.set_flag(db, "quiet", state_)


def chain_top(data):
    return next(
        (
            s["id"]
            for s in data["seats"].values()
            if s["skill"] == "pr-director" and sources.live(s) and binding.active(s)
        ),
        "operator",
    )


# --- delivery -------------------------------------------------------------


def line(row) -> str:
    return f"REASON|{row['source']}|{row['code']}|{row['subject']}|{row['revision']}"


def pause_state(data):
    """(fleet paused, paused seats, holds) from both pause sources. Caller holds the fleet lock."""
    with mail.database(data) as inbox:
        controls = []
        if inbox is not None:
            controls = list(
                inbox.execute(
                    "SELECT id,scope,target,slot FROM current CROSS JOIN message USING(id)"
                    " WHERE persistent=1 AND op='control' ORDER BY id"
                )
            )
    legacy = binding.legacy_paused()
    fleet = legacy or any(r["scope"] == "fleet" and r["slot"] == "pause" for r in controls)
    paused = set()
    for seat in data["seats"].values():
        member = mail.membership(seat)
        if any(r["slot"] == "pause" and (r["scope"], r["target"]) in member for r in controls) or (
            legacy and (seat.get("lane") or seat["skill"] == "pr-director")
        ):
            paused.add(seat["id"])
    return fleet, paused, {(r["scope"], r["target"], r["slot"]) for r in controls if r["slot"].startswith("hold.")}


# Sources whose reasons delivery checks again. Stall and quiet alerts are supervision and keep their own rules.
RECHECK = ("control", "inbox", "review", "classification", "decision", "landing", "board", "pr")


def stale_reasons(data, db, now, seat_ids, home=None) -> set:
    """IDs of open reasons of these seats that their source no longer holds now. Caller holds both locks.

    The collector publishes every few seconds, and not at all while it restarts. Delivery reads the same local
    sources again, so a changed assignment, target, decision, control or message never wakes a seat. No network.
    Nothing changes here: the next pass retires or supersedes these reasons, and current work stays pending."""
    seat_ids = sorted(set(seat_ids))
    if not seat_ids:
        return set()
    rows = db.execute(
        "SELECT id,seat,source,subject,revision FROM reason WHERE state IN ('pending','delivered')"
        f" AND seat IN ({','.join('?' * len(seat_ids))})",
        seat_ids,
    ).fetchall()
    needed = {r["source"] for r in rows} & set(RECHECK)
    if not needed:
        return set()
    desired = {}
    if needed & {"review", "classification", "decision", "landing"}:
        snap = sources.local(data, None, now, store.evidence(db, "pr"))
        for source in ("review", "classification", "decision", "landing"):
            desired[source] = snap.desired.get(source, [])
    if "pr" in needed:
        desired["pr"] = pull_reasons(data, db)
    if "board" in needed:
        desired["board"] = directive_rows(data, db, home or board_home())[0]
    if needed & {"control", "inbox"}:
        # Propagate a failed recheck so the CLI returns 2 and leaves the batch intact.
        with mail.database(data) as inbox:
            if inbox is not None:
                found = desired.setdefault("inbox", []), desired.setdefault("control", [])
                for sid in {r["seat"] for r in rows if r["source"] in ("control", "inbox")}:
                    seat = data["seats"].get(sid)
                    for row in sources.messages(data, inbox, seat) if seat and sources.live(seat) else ():
                        found[row[0] == "control"].append(row[1:])
    held = {source: {tuple(x[:3]) for x in rows_} for source, rows_ in desired.items()}
    return {
        r["id"]
        for r in rows
        if r["source"] in held and (r["seat"], r["subject"], r["revision"]) not in held[r["source"]]
    }


def eligible(data, row, paused, holds, stale=()) -> bool:
    if stale and row["id"] in stale:
        return False
    if paused or handoff_open(data, row["seat"]):
        if row["class"] not in store.URGENT:
            return False
    if row["source"] == "landing" and row["subject"].startswith(("grant:", "enqueue:")):
        pr = row["subject"].split(":", 1)[1]
        seat = data["seats"][row["seat"]]
        relevant = mail.scopes(seat) | {("pr", pr)}
        assignment = data.get("assignments", {}).get(row["seat"]) or {}
        item = next((q for q in data.get("landing", {}).get("queue", ()) if str(q["pr"]) == pr), {})
        if item.get("lane"):
            relevant.add(("lane", item["lane"]))
        issues = item.get("issues") or assignment.get("issues") or mail.targets(seat, "issue")
        relevant.update(("issue", str(n)) for n in issues)
        if any((scope, target, "hold.merge") in holds for scope, target in relevant):
            return False
    return True


def forward_line(seat, token, level) -> str:
    return f"FORWARD|seat={seat}|token={token}|level={level}"


def head_line(b, count, more) -> str:
    return f"WATCH-WAKE|token={b['token']}|seat={b['seat']}|reasons={count}|more={int(more)}"


def forward_head(seat, count, more) -> str:
    return f"WATCH-FORWARD|seat={seat}|forwards={count}|more={int(more)}"


_TOKEN, _SEAT = "w" + "0" * 24, "x" * 80
FORWARD_BYTES = len(forward_line(_SEAT, _TOKEN, 99)) + 1
HEAD_BYTES = max(len(head_line(dict(token=_TOKEN, seat=_SEAT), 99, 1)), len(forward_head(_SEAT, 99, 1))) + 1
OWN_REASONS = store.PAGE_REASONS - FORWARD_SLOTS
OWN_BYTES = store.PAGE_BYTES - HEAD_BYTES - FORWARD_SLOTS * FORWARD_BYTES


def order(rows):
    """Urgent reasons first, then the order they arrived."""
    return sorted(rows, key=lambda r: (r["class"] not in store.URGENT, r["id"]))


def select(rows):
    """The page a batch can hold: at most OWN_REASONS lines and OWN_BYTES, the rest overflows."""
    chosen, size = [], 0
    for r in order(rows):
        n = len(line(r).encode()) + 1
        if len(chosen) == OWN_REASONS or size + n > OWN_BYTES:
            break
        chosen.append(r)
        size += n
    return chosen


def eligible_pending(data, db, seat_id, paused, holds, stale=()):
    return [
        r
        for r in db.execute("SELECT * FROM reason WHERE seat=? AND state='pending' ORDER BY id", (seat_id,))
        if eligible(data, r, paused, holds, stale)
    ]


def members(db, bid):
    return db.execute(
        "SELECT reason.* FROM member JOIN reason ON reason.id=member.reason WHERE member.batch=? ORDER BY reason.id",
        (bid,),
    ).fetchall()


def make_batch(data, db, now, seat_id, execution, epoch, paused, holds, *, delivered, stale=()):
    rows = eligible_pending(data, db, seat_id, paused, holds, stale)
    chosen = select(rows)
    if not chosen:
        return None
    token = store.new_token()
    bid = db.execute(
        "INSERT INTO batch(token,seat,execution,subscription,created,delivered,state,more) VALUES(?,?,?,?,?,?,?,?)",
        (token, seat_id, execution, epoch, now, now if delivered else None, "open", int(len(rows) > len(chosen))),
    ).lastrowid
    for r in chosen:
        db.execute("INSERT INTO member VALUES(?,?)", (bid, r["id"]))
        db.execute("UPDATE reason SET state='delivered', changed=? WHERE id=?", (now, r["id"]))
    return db.execute("SELECT * FROM batch WHERE id=?", (bid,)).fetchone()


def current_batch(data, db, now, seat_id, execution, epoch, paused, holds, *, create=True, stale=()):
    """The open batch of this execution after a fresh check of every member, or a new one, or None.

    The token stays while every member is still delivered and eligible now and no eligible urgent reason
    waits outside it. Otherwise the batch is replaced: members that are still current return to pending,
    superseded and dropped ones stay closed, and a new batch starts with urgent reasons first. A batch of an
    older subscription or another execution is fenced first. `stale` holds reasons whose source changed since
    the last pass: they stay out of every batch."""
    for b in db.execute(
        "SELECT id FROM batch WHERE seat=? AND state='open' AND (execution!=? OR subscription!=?)",
        (seat_id, execution, epoch),
    ).fetchall():
        store.close_batch(db, now, b[0], "fenced")
    b = db.execute("SELECT * FROM batch WHERE seat=? AND state='open' ORDER BY id LIMIT 1", (seat_id,)).fetchone()
    if b is not None:
        rows = members(db, b["id"])
        if rows and all(r["state"] == "delivered" and eligible(data, r, paused, holds, stale) for r in rows):
            chosen = select(list(rows) + eligible_pending(data, db, seat_id, paused, holds, stale))
            if not any(r["state"] == "pending" and r["class"] in store.URGENT for r in chosen):
                return b
        store.close_batch(db, now, b["id"], "replaced")
    if not create:
        return None
    return make_batch(data, db, now, seat_id, execution, epoch, paused, holds, delivered=False, stale=stale)


def batch_lines(db, b, more=0) -> list[str]:
    rows = order(members(db, b["id"]))
    return [head_line(b, len(rows), b["more"] or more), *map(line, rows)]


def own_batch(data, db, now, seat_id, execution, epoch, paused, holds, stale=()):
    b = current_batch(data, db, now, seat_id, execution, epoch, paused, holds, stale=stale)
    if b is not None and b["delivered"] is None:
        db.execute("UPDATE batch SET delivered=? WHERE id=?", (now, b["id"]))
        b = db.execute("SELECT * FROM batch WHERE id=?", (b["id"],)).fetchone()
    return b


def ancestors(data, sid):
    seats = data["seats"]
    out = []
    node = seats.get(sid, {}).get("parent")
    while node in seats and node not in out:
        out.append(node)
        node = seats[node].get("parent")
    return out


def subscribed_children(data, supervisor):
    """Live descendants of this supervisor whose current execution is subscribed."""
    out = []
    for sid, seat in data["seats"].items():
        run = binding.active(seat)
        if (
            supervisor in ancestors(data, sid)
            and sources.live(seat)
            and run
            and store.subscription(data, sid, run["id"])
        ):
            out.append(sid)
    return out


def due(db, now, b, pending, waiter, level) -> bool:
    """One grace per level, never two. Level 0 is due one grace after delivery, or one grace after the oldest
    reason of undelivered work, or at once through a verified parent transport. Each later level is due one
    grace after the first forward of this batch, or after level 0 was due, whichever is earlier."""
    if b is not None and b["delivered"] is not None:
        start = b["delivered"] + store.GRACE_S
    else:
        rows = members(db, b["id"]) if b is not None else pending
        if not rows:
            return False
        start = min(r["created"] for r in rows) + (0 if waiter == "parent" else store.GRACE_S)
    if b is not None:
        first = db.execute("SELECT MIN(first) FROM forward WHERE batch=?", (b["id"],)).fetchone()[0]
        if first is not None:
            start = min(start, first)
    return now >= start + store.GRACE_S * level


def forwards(data, db, now, supervisor, paused, holds, *, items, size, children=None, stale=()):
    """Child batches this supervisor must forward unchanged, within `items` lines and `size` bytes.

    Returns (lines, deferred). Each batch is checked again first, so suppressed or superseded work is never
    forwarded. Only a child with a unique delivery route is forwarded. Deferred forwards go first next time."""
    candidates = []
    routes = receivers.routes(data["seats"])
    for sid in subscribed_children(data, supervisor) if children is None else children:
        chain_ = ancestors(data, sid)
        level = chain_.index(supervisor)
        if routes.get(sid) != "unique":
            continue
        # Skip this level while a closer supervisor still waits.
        if any(
            store.verified_waiter(data, db, a, (binding.active(data["seats"][a]) or {}).get("id"))
            for a in chain_[:level]
        ):
            continue
        run = binding.active(data["seats"][sid])
        sub = store.subscription(data, sid, run["id"])
        waiter = store.verified_waiter(data, db, sid, run["id"])
        b = current_batch(data, db, now, sid, run["id"], sub["epoch"], sid in paused, holds, create=False, stale=stale)
        if b is None:
            if waiter == "self":
                continue  # The child's own wait takes it.
            pending = eligible_pending(data, db, sid, sid in paused, holds, stale)
            if not due(db, now, None, pending, waiter, level):
                continue
            b = make_batch(
                data, db, now, sid, run["id"], sub["epoch"], sid in paused, holds, delivered=False, stale=stale
            )
            if b is None:
                continue
        elif (waiter == "self" and b["delivered"] is None) or not due(db, now, b, (), waiter, level):
            continue
        f = db.execute("SELECT * FROM forward WHERE batch=? AND seat=?", (b["id"], supervisor)).fetchone()
        if f is not None and now < f["next"]:
            continue
        candidates.append(((f["sent"] if f else 0), sid, b, level, f))
    out, used = [], 0
    candidates.sort(key=lambda c: (c[0], c[1]))
    for n, (_, sid, b, level, f) in enumerate(candidates):
        text = forward_line(sid, b["token"], level + 1)
        if len(out) >= items or used + len(text.encode()) + 1 > size:
            return out, len(candidates) - n
        attempts = (f["attempts"] if f else 0) + 1
        nxt = now + min(store.GRACE_S * 2 ** (attempts - 1), store.FORWARD_MAX_S)
        db.execute(
            "INSERT INTO forward VALUES(?,?,?,?,?,?) ON CONFLICT(batch,seat) DO UPDATE SET sent=excluded.sent,"
            " attempts=excluded.attempts, next=excluded.next",
            (b["id"], supervisor, now, attempts, nxt, now),
        )
        out.append(text)
        used += len(text.encode()) + 1
    return out, 0


def wake(data, db, now, seat_id, execution, epoch, paused, holds, *, own=True, home=None):
    """The complete output of one wait, at most PAGE_REASONS lines after the header and PAGE_BYTES in all.
    Returns (lines, batch). `own=False` is a forward-only wait: no batch of its own. Every reason it delivers or
    forwards is checked against its source again first."""
    children = subscribed_children(data, seat_id)
    stale = stale_reasons(data, db, now, ([seat_id] if own else []) + children, home)
    b = own_batch(data, db, now, seat_id, execution, epoch, seat_id in paused, holds, stale) if own else None
    lines = batch_lines(db, b) if b is not None else []
    used = sum(len(x.encode()) + 1 for x in lines[1:])
    room_items = store.PAGE_REASONS - max(0, len(lines) - 1)
    room_bytes = store.PAGE_BYTES - HEAD_BYTES - used
    sent, deferred = forwards(
        data, db, now, seat_id, paused, holds, items=room_items, size=room_bytes, children=children, stale=stale
    )
    if b is not None:
        lines = batch_lines(db, b, more=int(bool(deferred))) + sent
    elif sent:
        lines = [forward_head(seat_id, len(sent), bool(deferred)), *sent]
    return lines, b


def acknowledge(data, db, now, seat_id, execution, token) -> str:
    if token == "none" or not store.TOKEN.fullmatch(token or ""):
        raise state.Refused("not a delivery token: a forward-only wake has nothing to acknowledge")
    b = db.execute("SELECT * FROM batch WHERE token=?", (token,)).fetchone()
    if b is None or b["seat"] != seat_id or b["execution"] != execution:
        raise state.Refused("unknown token for this execution")
    if b["state"] == "acked":
        return "duplicate"
    if b["state"] == "replaced":
        raise state.Refused("replaced token: wait again for the current batch")
    sub = store.subscription(data, seat_id, execution)
    if b["state"] != "open" or not sub or sub["epoch"] != b["subscription"]:
        raise state.Refused("fenced token: wait again")
    db.execute("UPDATE batch SET state='acked', acked=? WHERE id=?", (now, b["id"]))
    # Only the delivered rows of this batch. A newer revision, or a later return of the same revision, is
    # another row and stays pending.
    db.execute(
        "UPDATE reason SET state='acked', changed=? WHERE state='delivered' AND id IN (SELECT reason FROM member WHERE batch=?)",
        (now, b["id"]),
    )
    db.execute("DELETE FROM forward WHERE batch=?", (b["id"],))
    db.execute("INSERT OR IGNORE INTO receipt VALUES(?,?,?,?,?)", (token, seat_id, execution, "ack", now))
    return "acked"


# --- the collector --------------------------------------------------------


class Stop(Exception):
    def __init__(self, code, line):
        super().__init__(line)
        self.code = code
        self.line = line


class Metered:
    """The forge for one read. Count every request and the bytes it returned, failures too.
    Refuse a new request after shutdown."""

    def __init__(self, forge, stopped):
        self.forge = forge
        self.stopped = stopped
        self.calls = 0
        self.size = 0

    def _call(self, fn, *args):
        if self.stopped.is_set():
            raise sources.SourceError("stopped")
        self.calls += 1
        try:
            r = fn(*args)
        except sources.SourceError as exc:
            self.size += exc.size
            raise
        self.size += r.size
        return r

    def rest(self, path):
        return self._call(self.forge.rest, path)

    def graphql(self, query, variables):
        return self._call(self.forge.graphql, query, variables)


class Read:
    """One forge read of one source, from the cursor it started at."""

    def __init__(self, name, cursor, started, forge):
        self.name = name
        self.cursor = cursor
        self.started = started
        self.forge = forge
        self.result = None
        self.error = None
        self.late = False
        self.done = threading.Event()


def spawn(work) -> None:
    threading.Thread(target=work, daemon=True).start()


class Collector:
    def __init__(self, generation, instance, supervisor, clock=None, forge=None, out=None, home=None):
        self.generation = generation
        self.instance = instance
        self.supervisor = supervisor  # (seat, execution)
        self.clock = clock or Clock()
        self.forge = forge
        self.out = out or sys.stdout
        self.home = home or board_home()
        self.local_done = time.monotonic()
        self.stopped = threading.Event()
        self.woken = threading.Event()
        self.rotation = 0
        self.reads = {}  # source -> the Read in flight
        self.due = {}  # source -> clock time of its next read
        self.spawn = spawn
        self.join_s = 5.0

    def say(self, text) -> None:
        print(text, file=self.out, flush=True)

    def beat(self) -> None:
        store.write_heartbeat(self.generation, self.instance, self.clock.now())

    def _beat_thread(self) -> None:
        while not self.stopped.wait(store.HEARTBEAT_S):
            if self.beating():
                try:
                    self.beat()
                except OSError:
                    pass

    def beating(self) -> bool:
        """A live thread is not a healthy loop. Beat only while local passes keep finishing."""
        return time.monotonic() - self.local_done < LOCAL_LATE_S

    def _check(self, data, db):
        """None while this generation may publish. Fence the generation when its supervisor binding ends."""
        if not store.generation_live(data, db, self.generation):
            return Stop(0, f"WATCH-STOPPED|fenced|generation={self.generation}")
        seat = data["seats"].get(self.supervisor[0])
        run = seat and binding.active(seat)
        if not run or run["id"] != self.supervisor[1]:
            store.fence_generation(db, self.clock.now(), self.generation, "binding")
            return Stop(1, f"WATCH-EXIT|binding|generation={self.generation}")
        return None

    def local_pass(self) -> None:
        now = self.clock.now()
        with store.locked() as data:
            with store.database(data, write=False) as db:
                prs = store.evidence(db, "pr")
            inbox_ok = True
            try:
                with mail.database(data) as inbox:
                    snap = sources.local(data, inbox, now, prs)
            except ValueError:
                inbox_ok = False
                snap = sources.local(data, None, now, prs)
            with store.database(data) as db:
                stop = self._check(data, db)
                if stop:
                    pass
                elif inbox_ok:
                    if store.record_ok(db, now, "local"):
                        self.say("WATCH-RESTORED|local")
                elif store.record_failure(db, now, "local", "inbox unreadable"):
                    self.say("WATCH-GAP|local|inbox unreadable")
                if not stop:
                    publish(data, db, now, snap, self.home, inbox_ok=inbox_ok)
                    supervise(data, db, now, snap, self.home)
                    metrics.record(data, db, now, snap, eligible)
        if stop:
            raise stop

    # --- forge reads ---------------------------------------------------------
    #
    # Each forge source has at most one read in flight. A read runs outside every lock, on its own thread in
    # `run`. It never delays the five-second local pass. The main loop settles a finished read under the locks:
    # it rechecks the generation, counts every request and commits the pages the read finished.

    def _prepare(self):
        with self._forge_transaction() as (data, db):
            plan = {n: (store.cursor(db, n), store.health(db, n)) for n in FORGE_SOURCES}
            return data, plan, sources.outstanding_prs(data)

    def _read(self, name, forge, data, cur, numbers):
        """Forge requests only. The caller holds no lock."""
        if name == "board":
            return sources.read_board(forge, data, cur, self._pointer())
        return sources.read_prs(forge, data, cur, numbers) if numbers else None

    def forge_pass(self) -> None:
        """Read every due source in turn on this thread. `run` uses the same reads on worker threads."""
        now = self.clock.now()
        data, plan, numbers = self._prepare()
        order = list(FORGE_SOURCES)
        order = order[self.rotation % 2 :] + order[: self.rotation % 2]
        self.rotation += 1
        for name in order:
            cur, h = plan[name]
            if now < h["next"]:
                continue
            read = Read(name, cur, now, Metered(self.forge, threading.Event()))  # The caller waits; no shutdown.
            try:
                read.result = self._read(name, read.forge, data, cur, numbers)
            except Exception as exc:
                read.error = exc
            self._settle(read)

    def _launch(self, now) -> None:
        due = [n for n in FORGE_SOURCES if n not in self.reads and now >= self.due.get(n, now)]
        if not due:
            return
        data, plan, numbers = self._prepare()
        for name in due:
            cur, h = plan[name]
            if now < h["next"]:  # A durable backoff, also across a restart.
                self.due[name] = h["next"]
                continue
            read = Read(name, cur, now, Metered(self.forge, self.stopped))
            self.reads[name] = read

            def work(read=read):
                try:
                    read.result = self._read(read.name, read.forge, data, read.cursor, numbers)
                except Exception as exc:
                    read.error = exc
                finally:
                    read.done.set()
                    self.woken.set()

            self.spawn(work)

    def _reap(self, now) -> bool:
        """Settle finished reads. Report a read past its bound once as a gap. It keeps its one slot."""
        settled = False
        for name, read in list(self.reads.items()):
            if read.done.is_set():
                del self.reads[name]
                h = self._settle(read)
                self.due[name] = h["next"] if h["failing"] is not None else read.started + SWEEP_S
                settled = True
            elif not read.late and now - read.started >= READ_LATE_S:
                read.late = True
                with self._forge_transaction() as (data, db):
                    if store.record_failure(db, now, name, "stalled"):
                        self.say(f"WATCH-GAP|{name}|stalled")
        return settled

    def _settle(self, read) -> dict:
        """Count every request, commit the finished pages, then record the source's health."""
        now = self.clock.now()
        error = read.error
        result = read.result if error is None else getattr(error, "partial", None)
        with self._forge_transaction() as (data, db):
            store.count(db, read.name, calls=read.forge.calls, size=read.forge.size, errors=int(error is not None))
            # Compare and set: commit only over the cursor this read started from.
            if store.cursor(db, read.name) == read.cursor:
                if result is not None:
                    self._apply(db, now, read.name, result)
                if read.name == "pr" and error is None:
                    # Missing records rotate through the retry slots on the regular sweep.
                    # Only transport failures should delay unrelated PRs.
                    if result is None:
                        store.set_cursor(db, now, "pr", {})
                    if result and result.cursor.get("retry"):
                        if store.record_failure(db, now, "pr-records", "incomplete PR evidence"):
                            self.say("WATCH-GAP|pr-records|incomplete PR evidence")
                    elif store.record_ok(db, now, "pr-records"):
                        self.say("WATCH-RESTORED|pr-records")
            if error is None:
                if store.record_ok(db, now, read.name):
                    self.say(f"WATCH-RESTORED|{read.name}")
            else:
                detail = str(error) if isinstance(error, sources.SourceError) else f"read error|{type(error).__name__}"
                if store.record_failure(db, now, read.name, detail, getattr(error, "retry_after", None)):
                    self.say(f"WATCH-GAP|{read.name}|{detail}")
            return store.health(db, read.name)

    @contextmanager
    def _forge_transaction(self):
        """Check the supervisor as well as the generation. Commit any fence before stopping."""
        with store.locked() as data, store.database(data) as db:
            stop = self._check(data, db)
            if not stop:
                yield data, db
                return
        raise stop

    def _pointer(self):
        try:
            text = (self.home / "active-board").read_text().strip()
            return int(text) if text.isdigit() else None
        except OSError:
            return None

    def _apply(self, db, now, name, result) -> None:
        if name == "board":
            # An edit can turn a directive into prose. Never infer removal from an unseen comment.
            verified = {row[:2] for row in result.directives}
            db.executemany(
                "DELETE FROM evidence WHERE source='directive' AND subject=?",
                ((f"{board}:{cid}",) for board, cid in result.observed - verified),
            )
            if result.unresolved:
                seen = store.flag(db, "unresolved-directives", [])
                for board, cid, _, _ in result.unresolved:
                    key = f"{board}:{cid}"
                    if key not in seen:
                        self.say(f"WATCH-UNRESOLVED|board={board}|comment={cid}")
                        seen.append(key)
                store.set_flag(db, "unresolved-directives", seen[-512:])
            for board, cid, lane, revision in sorted(result.directives, key=lambda d: d[1]):
                store.set_evidence(db, now, "directive", f"{board}:{cid}", dict(id=cid, lane=lane, revision=revision))
            if result.board:
                store.set_flag(db, "board", result.board)
            if result.top:
                store.set_flag(db, "board-seen", max(result.top, store.flag(db, "board-seen") or 0))
            if result.complete and result.board:
                # A reconciliation request waits for a complete snapshot, never a partial one.
                store.set_flag(db, "board-top", max(result.top, store.flag(db, "board-top") or 0))
        else:
            for pr, ev in result.evidence.items():
                store.set_evidence(db, now, "pr", str(pr), ev)
        # The cursor commits with the evidence it covers, never before.
        store.set_cursor(db, now, name, result.cursor)

    def run(self, max_steps=None) -> int:
        clock = self.clock
        self.stopped = threading.Event()
        self.reads, self.due = {}, {}
        thread = None
        if getattr(clock, "real", False):
            thread = threading.Thread(target=self._beat_thread, daemon=True)
            thread.start()
        next_beat = next_local = clock.now()
        steps = 0
        try:
            self.say(f"WATCH-ARMED|generation={self.generation}|mode=shadow")
            while max_steps is None or steps < max_steps:
                steps += 1
                now = clock.now()
                if thread is None and now >= next_beat:
                    self.beat()
                    next_beat = now + store.HEARTBEAT_S
                if self._reap(now):
                    next_local = now  # Publish new evidence now.
                if now >= next_local:
                    self.local_pass()
                    self.local_done = time.monotonic()
                    next_local = now + LOCAL_S
                self._launch(now)
                wake = [next_local] + [self.due[n] for n in FORGE_SOURCES if n not in self.reads and n in self.due]
                wake += [r.started + READ_LATE_S for r in self.reads.values() if not r.late]
                if any(r.done.is_set() for r in self.reads.values()):
                    wake.append(clock.now())  # Settle a finished read without waiting for the next local pass.
                if thread is None:
                    wake.append(next_beat)
                self._sleep(max(0.0, min(wake) - clock.now()))
            return 0
        except Stop as stop:
            self.say(stop.line)
            return stop.code
        finally:
            # No request starts after this. A read still in flight is never settled.
            self.stopped.set()
            for read in self.reads.values():
                read.done.wait(self.join_s)

    def _sleep(self, seconds) -> None:
        """A finished read ends the wait early on the real clock."""
        if getattr(self.clock, "real", False):
            self.woken.wait(seconds)
            self.woken.clear()
        else:
            self.clock.sleep(seconds)

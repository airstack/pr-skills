"""One generation-fenced waiter. No heartbeat or durable hint queue."""

from dataclasses import dataclass
import time
from . import views, claims, seats, mail, router
lazy from . import machines
from .store import Failure, uid


@dataclass(frozen=True)
class Wait:
    owner: seats.Token
    token: str
    generation: int
    started: float
    deadline: float
    batch: float
    warning: str

    def check(self, db):
        seat = self.owner.check(db)
        if not db.execute(
            """SELECT 1 FROM waits WHERE seat=? AND execution=? AND generation=? AND token=? AND boot=?""",
            (
                self.owner.seat,
                self.owner.execution,
                self.generation,
                self.token,
                claims.BOOT,
            ),
        ).fetchone():
            raise Failure("FENCED", message="Wait replaced · stop this waiter")
        return seat


def live(row):
    return (
        row
        and row["boot"] == claims.BOOT
        and row["deadline"] > time.monotonic()
        and not claims.gone(row["process"])
    )


def mark_wait(db, seat):
    # One expired lease per seat. The holder records wall time across boots.
    db.execute(
        """INSERT OR REPLACE INTO leases VALUES('last-wait',?,?,?,0,1)""",
        (seat, str(time.time()), claims.BOOT),
    )


def arm(tx, token, roles, timeout, batch, takeover, process):
    seat = token.check(tx.db)
    bounds = roles.get(seat["role"], {})
    timeout = timeout if timeout is not None else bounds.get("timeout", 600)
    default_batch = 30 if seat["role"] in ("director", "coordinator") else 1
    batch = batch if batch is not None else bounds.get("batch_window", default_batch)
    seconds = max(
        bounds.get("min_timeout", 0.01), min(timeout, bounds.get("max_timeout", 3600))
    )
    window = max(bounds.get("min_batch", 0), min(batch, bounds.get("max_batch", 60)))
    warning = (
        ""
        if (timeout, batch) == (seconds, window)
        else f"Clamped timeout to {seconds}s and batch window to {window}s"
    )
    old = tx.db.execute("SELECT * FROM waits WHERE seat=?", (token.seat,)).fetchone()
    if not takeover and live(old):
        raise Failure(
            "ALREADY_WAITING",
            message="same session: do nothing / other session: --takeover",
        )
    generation = seat["wait_generation"] + 1
    started = time.monotonic()
    w = Wait(token, uid(), generation, started, started + seconds, window, warning)
    seats.clear_alerts(tx, token.seat, end_unknown=True)
    tx.db.execute(
        "UPDATE seats SET wait_generation=? WHERE id=?",
        (generation, token.seat),
    )
    tx.db.execute(
        "INSERT OR REPLACE INTO waits VALUES(?,?,?,?,?,?,?)",
        (
            token.seat,
            token.execution,
            generation,
            w.token,
            process,
            claims.BOOT,
            w.deadline,
        ),
    )
    if seat["role"] in tx.routing.scope_roles.values():
        mark_wait(tx.db, token.seat)
    if old:
        tx.event(
            "wait.ended", token.seat, old["generation"], seat=token.seat,
            outcome="replaced", wait_execution=old["execution"], live=bool(live(old)),
        )
    tx.event(
        "wait.started", token.seat, generation, seat=token.seat,
        timeout=seconds, batch_window=window, takeover=takeover,
    )
    return w


def wake_kind(db, seat):
    urgent = db.execute(
        "SELECT max(urgent) FROM current_obligations WHERE seat=? AND shown_at IS NULL AND closed IS NULL AND expires>?",
        (seat, time.time()),
    ).fetchone()[0]
    if urgent is not None:
        return "urgent_obligation" if urgent else "obligation"
    if db.execute(
        "SELECT 1 FROM news WHERE seat=? AND presented=0 AND wake=1", (seat,)
    ).fetchone():
        return "news"


def pending(db, seat):
    kind = wake_kind(db, seat)
    return 2 if kind == "urgent_obligation" else int(bool(kind))


def finish(tx, w):
    seat = w.check(tx.db)
    now = time.monotonic()
    timed_out = now >= w.deadline
    wake = None if timed_out else wake_kind(tx.db, w.owner.seat)
    if not timed_out and not wake:
        return
    page = views.compact(
        tx.db, w.owner.seat, present=not timed_out, waiting=True, accountable=tx.routing.assignment_role
    )
    if timed_out:
        # Without this line, the seat states below it read as the reason for the wake.
        limit = max(0, round(w.deadline - w.started))
        limit = f"{limit // 60}m" if limit and limit % 60 == 0 else f"{limit}s"
        page.lines.insert(1, f"Wait timed out after {limit} · start it again while you hold work")
    tx.db.execute("DELETE FROM waits WHERE seat=? AND token=?", (w.owner.seat, w.token))
    if seat["role"] in tx.routing.scope_roles.values():
        mark_wait(tx.db, w.owner.seat)
    tx.execution = w.owner.execution
    tx.event(
        "wait.ended", w.owner.seat, w.generation, seat=w.owner.seat,
        outcome="timeout" if timed_out else "woke",
        elapsed=round(now - w.started, 6), wake=wake,
    )
    return page


# Neither state has pending work in T3. Only idle-unsettled permits an automatic wake.
UNSETTLED = ("idle-unsettled", "cancelled")


def unattended(row, grace, machine):
    """No wait, recent activity or harness process. T3 also ends healthy idle processes."""
    return (
        time.time() - (row["last_seen"] or 0) >= grace
        and not (row["process"] and live(row))
        and seats.gone(row["instance"], machine)
    )


def refresh_failed(row):
    """Missing evidence cannot prove a stall. A wake can still verify the thread itself."""
    return row["availability"] is None and row["restriction"] is not None


# T3 starts a paused thread again when its background command, its thread wait or its
# snooze ends. After a failed, interrupted or unknown status it does not.
RESUMES = ("waiting", "completed", "idle", "preparing", "queued", "starting", "running")
PAUSE_LIMIT = 2 * 3600


def will_resume(row):
    """Paused by T3 itself. After the limit, the pause counts as a missing listener."""
    return (
        row["availability"] == "paused" and row["thread_status"] in RESUMES
        and not row["retired"] and time.time() - (row["last_seen"] or 0) < PAUSE_LIMIT
    )


def unknown_claim(db, row):
    if not refresh_failed(row) or row["retired"] or row["deaf_since"] is not None or live(row) or not claims.t3(row["provider"]):
        return False
    idle = time.time() - row["last_seen"]
    if idle < 900 or not db.execute(
        "SELECT 1 FROM assignments WHERE claimant=? AND status='claimed'", (row["id"],)
    ).fetchone():
        return False
    # Allow a full pass at two claims per poll, including the worker budget.
    count = db.execute("SELECT count(DISTINCT claimant) FROM assignments WHERE status='claimed'").fetchone()[0]
    return idle > ((count + 1) // 2) * (60 + 45)


def warned_unknown(db, row):
    """Whether warn_unknown reported this inactive period and the claim is still unknown."""
    return unknown_claim(db, row) and db.execute(
        "SELECT 1 FROM leases WHERE kind='unknown' AND key=?", (f"{row['id']}/{row['last_seen']}",)
    ).fetchone() is not None


def warn_unknown(tx, row):
    # One warning per inactive period. Leave deaf_since for a confirmed stall.
    if not claims.away(row, tx.machine_id) and unknown_claim(tx.db, row) and claims.acquire(
        tx, "unknown", f"{row['id']}/{row['last_seen']}", uid(), float("inf")
    ):
        seats.state_alert(tx, row, seats.UNKNOWN)


def away(row, machine):
    """The outage that hides the state of this seat. An explicit retirement stays known."""
    if row["retired"] is None or row["auto_memberships"] is not None:
        return claims.away(row, machine)


def reachability(row, grace, machine):
    if away(row, machine):
        return "unreachable"
    if row["process"] and live(row):
        return "listening"
    if row["availability"] in ("waiting", "archived", "missing"):
        return row["availability"]
    if row["retired"] is not None:
        return "retired"
    if refresh_failed(row):
        return "unknown"
    if row["availability"] == "idle-unsettled" and unattended(row, grace, machine):
        return "wakeable-unsettled"
    if row["availability"]:
        return row["availability"]
    if time.time() - (row["last_seen"] or 0) < grace:
        return "working"
    return "dormant" if seats.gone(row["instance"], machine) else "unknown"


def held(row):
    return row["wake_error"] in ("pending", "uncertain")


def can_wake(row, grace, machine):
    return not live(row) and not claims.away(row, machine) and (row["availability"] == "dormant" or (
        row["availability"] == "idle-unsettled" and unattended(row, grace, machine)
    ))


def unread(db, seat, *, for_wake=True):
    """Only new, actionable inbox items can initiate a T3 wake."""
    now = time.time()
    return db.execute(
        """SELECT max(o.seq) FROM obligations o JOIN messages m ON m.id=o.subject AND m.rev=o.rev
           JOIN seats s ON s.id=o.seat JOIN revisions r ON r.subject=m.id AND r.rev=m.rev
           WHERE o.seat=? AND o.closed IS NULL AND o.shown_at IS NULL AND o.expires>?
           AND r.type!='inbox.revised'
           AND NOT EXISTS (SELECT 1 FROM directives d WHERE d.subject=m.id AND d.rev=m.rev)
           AND (o.urgent OR o.needs_response OR EXISTS (
               SELECT 1 FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
               WHERE x.topic=m.topic AND a.claimant=o.seat AND a.status='claimed'))
           AND (NOT ? OR (o.opened>max(?,coalesce(s.deaf_since,0))
                          AND o.seq>coalesce((SELECT CAST(holder AS INTEGER) FROM leases
                                      WHERE kind='wake-through' AND key=o.seat),0)))""",
        (seat, now, for_wake, now - 86400),
    ).fetchone()[0]


WAKING_NEWS = """seat=? AND wake AND NOT presented
    AND (kind LIKE 'follow-ended:%' OR
        (kind IN ('changes_requested','failure','error','merge conflict') AND EXISTS (
            SELECT 1 FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
            WHERE x.topic=news.topic AND a.claimant=news.seat AND a.status='claimed')) OR (
        kind IN ('merged','closed','green','approved','open')
        AND NOT EXISTS (SELECT 1 FROM seats WHERE id=news.seat AND retired IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM subscriptions s WHERE s.seat=news.seat AND s.topic=news.topic)))"""


def pending_news(db, seat):
    return db.execute(f"SELECT 1 FROM news WHERE {WAKING_NEWS} LIMIT 1", (seat,)).fetchone()


def queue_unread(tx, row):
    if not row["role"]:
        return  # Nothing wakes this seat, so mail must not hold up its retirement check.
    seat = row["id"]
    # A listener can consume NEWS directly. For T3, move its wake to one
    # durable inbox item. Older writers also leave NEWS when a follow ends.
    for topic, outcome in tx.db.execute(
        f"UPDATE news SET wake=0 WHERE {WAKING_NEWS} RETURNING topic,kind", (seat,)
    ).fetchall():
        prefix = "Follow ended · " if outcome.startswith("follow-ended:") else ""
        title = f"{prefix}{topic} · {outcome.removeprefix('follow-ended:')}"
        mail.notice(tx, seat, title, urgent=True, reason="follow-ended" if prefix else "pr-result")
    if not held(row) and unread(tx.db, seat):
        # A new wake must not release the unread item as an incidental copy.
        if fresh_sample(row, time.time()):
            router.settle_notices(tx, seat, shown_only=True)
        tx.wake_targets.add(seat)
        return True


# A reviewer can get its turn back without a trace in AOS, so the wait must end.
REVIEW_WAIT_SECONDS = 3600


def dependencies(db, seat, owner, cache):
    """Return live waits and whether they cover all of this seat's claims."""
    if seat in cache:
        return cache[seat]
    # Issue scopes alongside a PR add no review. Keep claims with no PR as a NULL row.
    claims = db.execute(
        """SELECT a.role,x.topic FROM assignments a LEFT JOIN assignment_scopes x
           ON x.assignment=a.id AND x.topic GLOB 'pr:*'
           WHERE a.claimant=? AND a.status='claimed'""", (seat,)
    ).fetchall()
    if not claims:
        return [], False

    def owners(topic):
        key = ("owners", topic)
        if key not in cache:
            cache[key] = [other for other, in db.execute(
                """SELECT a.claimant FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
                   JOIN seats s ON s.id=a.claimant AND s.retired IS NULL
                   LEFT JOIN threads h ON h.seat=s.id
                   WHERE x.topic=? AND a.status='claimed' AND a.role=?
                   AND coalesce(h.status,'') NOT IN ('interrupted','failed')""", (topic, owner)
            )]
        return [other for other in cache[key] if other != seat]

    def author(topic):
        """An owner can claim only the issue. Without an owner claim on the PR, its last author owes the fix."""
        return [other for other, in db.execute(
            """SELECT s.id FROM (SELECT actor,at FROM workflow WHERE topic=:topic
                                 AND kind IN ('pr create','pr ready') ORDER BY at DESC LIMIT 1) w
               CROSS JOIN seats s ON s.id=w.actor LEFT JOIN threads h ON h.seat=s.id
               WHERE s.id!=:seat AND s.retired IS NULL
               AND coalesce(h.status,'') NOT IN ('interrupted','failed')
               AND EXISTS(SELECT 1 FROM assignments a WHERE a.claimant=s.id AND a.status='claimed'
                          AND a.role=:owner AND a.created<=w.at)
               AND NOT EXISTS(SELECT 1 FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
                              WHERE x.topic=:topic AND a.status IN ('pending','claimed') AND a.role=:owner)""",
            dict(topic=topic, seat=seat, owner=owner)
        )]

    waits = []
    for topic, condition in db.execute(
        """SELECT f.topic,f.condition FROM subscriptions f JOIN topics t ON t.id=f.topic
           WHERE f.seat=? AND f.directive='' AND coalesce(t.verdict,'') NOT IN ('closed','merged',f.condition)
           ORDER BY f.topic""", (seat,)
    ):
        waits.extend((other, f"{topic} until {condition}") for other in owners(topic))

    # Follows are seat-wide. A review request covers only its own PR.
    covered = True
    following = bool(waits)
    for role, topic in claims:
        if role not in ("reviewer", "security-reviewer"):
            if not following:
                covered = False
            continue
        if not topic:
            covered = False
            continue
        from . import verdicts

        request = next((r for r in verdicts.requests(db, topic, reviewer=seat) if r.open), None)
        if not request or not request.recorded or time.time() >= request.recorded + REVIEW_WAIT_SECONDS:
            covered = False
            continue
        # A harness can resume a reviewer without AOS mail. Reading or closing
        # a recheck in the same execution also leaves the turn with the reviewer.
        if db.execute(
            """SELECT 1 FROM seats s LEFT JOIN executions e ON e.id=s.execution
               LEFT JOIN threads t ON t.seat=s.id
               WHERE s.id=:seat AND (e.started>:recorded OR t.status IN ('failed','interrupted','cancelled'))
               UNION ALL
               SELECT 1 FROM obligations o CROSS JOIN messages m ON m.id=o.subject
               JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
               WHERE o.seat=:seat AND o.opened>:recorded AND (m.topic=:topic OR m.topic GLOB 'dm:*')
               AND p.author!=:seat AND p.kind IN ('send','ask','reply') LIMIT 1""",
            dict(topic=topic, seat=seat, recorded=request.recorded)
        ).fetchone():
            covered = False
            continue
        active = owners(topic) or author(topic)
        if not active:
            covered = False
        waits.extend((other, f"a fix on {topic}") for other in active)
    cache[seat] = waits, covered
    return waits, covered


def parked(db, row, owner="owner", *, cache=None):
    """A claimant can wait on another live claim, but never on itself."""
    seat = row["id"]
    if (not owner or not claims.t3(row["provider"]) or row["availability"] != "dormant"
            or row["retired"] is not None or row["wake_error"] or live(row)):
        return
    if cache is None:
        cache = {}
    waits, covered = dependencies(db, seat, owner, cache)
    if not covered or unread(db, seat, for_wake=False) or pending_news(db, seat):
        return
    if db.execute(
        """SELECT 1 FROM current_obligations WHERE seat=? AND closed IS NULL
           AND needs_response AND expires>? LIMIT 1""", (seat, time.time())
    ).fetchone():
        return
    # Walk both kinds of wait depth first. Bound dense graphs by seat and depth.
    pending = [(other, 1) for other, _ in waits]
    seen = set()
    while pending:
        other, depth = pending.pop()
        if other == seat or depth == 8:
            return
        if (other, depth) not in seen:
            seen.add((other, depth))
            edges, _ = dependencies(db, other, owner, cache)
            pending.extend((target, depth + 1) for target, _ in edges)
    return f"parked · waits for {waits[0][1]}"


# A supervisor that acknowledged a dormant alert knows about the seat for this long.
ALERT_REPEAT = 7200


def acknowledged(store, row, now):
    """The current supervisor saw this alert, and the seat has the same work since then.

    The run must have ended normally and the seat must hold a claim. New work, a failed
    run, a failed wake or another supervisor gets a new alert at once.
    """
    db, seat = store.db, row["id"]
    if row["availability"] != "dormant" or row["wake_error"] or not db.execute(
        """SELECT 1 FROM threads t JOIN assignments a ON a.claimant=t.seat AND a.status='claimed'
           WHERE t.seat=? AND t.status IN ('completed','idle') LIMIT 1""", (seat,)
    ).fetchone():
        return False
    parent = seats.supervisor(store, seat)
    alias = db.execute("SELECT alias FROM seats WHERE id=?", (seat,)).fetchone()[0]
    # Start at recent closures: the supervisor's whole inbox can be long.
    return parent is not None and db.execute(
        """SELECT 1 FROM obligations o INDEXED BY obligation_history
           CROSS JOIN mail m ON m.subject=o.subject AND m.rev=o.rev
           WHERE o.closed_at>? AND o.closed='ack' AND o.seat=? AND m.author='system' AND m.kind='notice'
             AND instr(m.title,?)=1
             AND NOT EXISTS(SELECT 1 FROM assignments a WHERE a.claimant=? AND a.status='claimed' AND a.updated>m.created)
             AND NOT EXISTS(SELECT 1 FROM obligations q WHERE q.seat=? AND q.closed IS NULL
                            AND q.needs_response AND q.opened>m.created)
           LIMIT 1""",
        (now - ALERT_REPEAT, parent, seats.alert_prefix(alias, True) + "dormant", seat, seat),
    ).fetchone() is not None


def defer_dormant(store, row, grace, *, write=False, cache=None, lost=False):
    seat = row["id"]
    if parked(store.db, row, store.routing.park_owner, cache=cache):
        if write:
            seats.clear_alerts(store, seat)
        return True
    # Another worker may be delivering this sample's wakes one at a time.
    if (claims.t3(row["provider"]) and fresh_sample(row, time.time())
            and can_wake(row, grace, store.machine_id) and (
                unread(store.db, seat) or pending_news(store.db, seat))):
        return True
    if lost:
        return False
    # An older claim may already be overdue when its dependency clears.
    # Give the wake a listener grace period, even if T3 settles immediately.
    if row["availability"] == "dormant" and not row["wake_error"] and store.db.execute(
        """SELECT 1 FROM current_obligations o JOIN obligation_reasons r ON r.event=o.event
           WHERE o.seat=? AND o.closed IS NULL AND o.shown_at IS NULL AND o.opened>?
           AND r.reason IN ('follow-ended','pr-result') LIMIT 1""", (row["id"], time.time() - grace)
    ).fetchone() is not None:
        return True
    return acknowledged(store, row, time.time())


def describe(row, grace, machine, *, show_thread=True, parking=None, compact=False):
    if outage := away(row, machine):
        return str(outage)
    state = parking or reachability(row, grace, machine)
    if state == "retired" and row["auto_memberships"] is not None:
        state = "auto-retired"
    needs_hint = state in (*UNSETTLED, "wakeable-unsettled", "paused", "dormant", "auto-retired", "waiting", "unknown")
    if show_thread and row["role"] and row["thread"]:
        state += " · thread " + ("" if compact else row["thread"] + " ") + row["thread_status"]
        if row["settled_at"] and row["settled"]:
            state += f" · settled {row['settled_at']}"
        if row["restriction"]:
            state += " · " + row["restriction"]
        if held(row):
            return state + " · wake uncertain"
        if row["wake_error"]:
            state += f" · wake failed ({row['wake_error']})"
        if row["hint"] and (row["wake_error"] or needs_hint):
            state += " · " + claims.hint(row, machine, row["hint"])
    return state


# Direct mail can still reach an auto-retired seat. An old board notice
# alone never warrants reassigning that seat's work.
WORK = """SELECT o.seat FROM current_obligations o
          WHERE o.closed IS NULL AND o.opened<=? AND o.expires>?
          AND NOT EXISTS (SELECT 1 FROM directives d JOIN seats s ON s.id=o.seat
                          WHERE d.subject=o.subject AND d.rev=o.rev AND s.retired IS NOT NULL)
          UNION ALL SELECT claimant FROM assignments WHERE status='claimed'"""


def has_work(db, seat):
    now = time.time()
    return db.execute(
        f"SELECT 1 FROM ({WORK}) WHERE seat=? LIMIT 1", (now, now, seat)
    ).fetchone() is not None


# Start at the seat's own questions. Other seats' obligations can be numerous.
# A question can wait in pending_mail until the accountable assignment is claimed.
ASKED = """SELECT 1 FROM mail m WHERE m.author=? AND m.kind='ask' AND m.expired=0 AND m.expires>?
    AND (EXISTS(SELECT 1 FROM obligations o WHERE o.subject=m.subject AND o.rev=m.rev
                AND o.closed IS NULL AND o.needs_response AND o.expires>?)
      OR EXISTS(SELECT 1 FROM pending_mail p JOIN assignments a ON a.id=p.assignment
                WHERE p.subject=m.subject AND p.rev=m.rev AND a.status='pending' AND a.role=?))
    LIMIT 1"""


def holds_work(db, seat, accountable):
    """Open work, a follow, an unanswered question this seat asked or a child seat."""
    now = time.time()
    return has_work(db, seat) or db.execute(
        """SELECT 1 FROM subscriptions WHERE seat=?
           UNION ALL SELECT 1 FROM seats WHERE parent=? AND retired IS NULL
           LIMIT 1""",
        (seat, seat),
    ).fetchone() is not None or db.execute(
        ASKED, (seat, now, now, accountable)
    ).fetchone() is not None


def lead_gap(db, seat, execution, leads, accountable, *, diagnostic=False):
    """Describe a missing waiter. A paused lead needs attention even during grace."""
    row = db.execute(
        """SELECT s.role,s.started,l.holder,w.process,w.boot,w.deadline,
                  t.availability
           FROM seats s
           LEFT JOIN leases l ON l.kind='last-wait' AND l.key=s.id
           LEFT JOIN waits w ON w.seat=s.id LEFT JOIN threads t ON t.seat=s.id
           WHERE s.id=? AND s.execution=? AND s.retired IS NULL""",
        (seat, execution),
    ).fetchone()
    if not row or row["role"] not in leads or (row["process"] and live(row)):
        return
    # A harness wake changes the execution even when nobody has waited.
    recorded = row["holder"] is not None
    since = float(row["holder"]) if recorded else row["started"]
    minutes = int((time.time() - since) / 60)
    if minutes < 15 and not (diagnostic and row["availability"] == "paused"):
        return
    # Check explicit memberships first. A lead with a claim of its own
    # already qualifies through holds_work.
    if db.execute(
        """SELECT 1 FROM memberships m JOIN assignments a ON a.board=m.board
           WHERE m.seat=? AND a.status='claimed' AND (? OR a.lane=m.lane) LIMIT 1""",
        (seat, row["role"] == leads[0]),
    ).fetchone() or holds_work(db, seat, accountable):
        if diagnostic:
            return "open work, no waiter" + (f" for {max(0, minutes)} min" if recorded else "")
        return f"none for {minutes} min" if recorded else "no wait recorded"


def no_wait_status(db, token, role, routing):
    gap = lead_gap(db, token.seat, token.execution,
                   (routing["board"], routing["lane"]), routing["assignment"])
    if gap:
        return f"{gap} · run aos seat start {role}, then aos inbox --wait in the background"


def fresh_sample(row, now):
    refreshed = row["refreshed_at"]
    return refreshed is not None and refreshed >= max(now - 60, row["last_seen"])


def defer_notices(store, row):
    # The sampler never revisits missing threads. Keep their stranded alert.
    return row["availability"] != "missing" and router.releasable_notices(
        store, row["id"], require_all=True
    )


def clear_if_finished(tx, seat):
    if not has_work(tx.db, seat):
        seats.clear_alerts(tx, seat, end_unknown=True)
        return True


def stranded(tx, row, reason="dormant", *, uncertain=False, lost=False):
    """Tell the supervisor. `lost` means that no other wake follows, so an older acknowledgement does not count."""
    if not row["role"]:
        return
    if uncertain:
        tx.db.execute("UPDATE seats SET deaf_since=? WHERE id=?", (time.time(), row["id"]))
        seats.state_alert(tx, row, seats.UNCERTAIN, stranded=True)
        return
    if held(row) or claims.away(row, tx.machine_id):
        return
    if reason in ("dormant", "wakeable-unsettled") and defer_dormant(
        tx, row, tx.routing.listener_grace, write=True, lost=lost
    ):
        return
    released = False
    if fresh_sample(row, time.time()):
        released = router.settle_notices(tx, row["id"])
    elif defer_notices(tx, row):
        # Wait for a fresh sample before closing mail or alerting the supervisor.
        return
    # A child, follow or outstanding write can prevent retirement without
    # leaving any assignment or mail for the supervisor to reassign.
    check_work = reason == "dormant" or row["availability"] in UNSETTLED or row["retired"] is not None or (released and row["wake_error"])
    if check_work and clear_if_finished(tx, row["id"]):
        return
    if tx.db.execute(
        "UPDATE seats SET deaf_since=? WHERE id=? AND deaf_since IS NULL",
        (time.time(), row["id"]),
    ).rowcount:
        hint = row["hint"] if row["availability"] not in ("archived", "missing") else None
        seats.state_alert(tx, row, reason, stranded=True, child_hint=hint, action="reassign its work")


def health(db, seat, grace, *, machine=None, running=False, completion=True, source=True, park_owner="owner"):
    if not source:
        return "source-down"
    if not completion:
        return "lost harness completion"
    row = db.execute(
        "SELECT * FROM presence WHERE id=?",
        (seat,),
    ).fetchone()
    if row["retired"] and row["auto_memberships"] is None:
        return "retired"
    if running or row["availability"] == "working" or row["last_seen"] and time.time() - row["last_seen"] < grace:
        return "busy"
    if live(db.execute("SELECT * FROM waits WHERE seat=?", (seat,)).fetchone()):
        return "listening"
    if refresh_failed(row):
        return "unknown"
    if will_resume(row):
        return "paused"
    if parked(db, row, park_owner):
        return "parked"
    oldest = db.execute(
        "SELECT min(opened) FROM current_obligations WHERE seat=? AND closed IS NULL AND expires>?",
        (seat, time.time()),
    ).fetchone()[0]
    if oldest is not None and time.time() - oldest >= grace:
        return "deaf"
    if db.execute(
        "SELECT 1 FROM assignments WHERE claimant=? AND status='claimed' LIMIT 1",
        (seat,),
    ).fetchone():
        return "gone" if seats.gone(row["instance"], machine) else "stalled"
    return "gone" if row["auto_memberships"] is not None else "quiet"


def supervise(tx, seat, grace):
    row = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    if not row["role"] or refresh_failed(row) or claims.away(row, tx.machine_id):
        return
    state = reachability(row, grace, tx.machine_id)
    if state in ("working", "listening"):
        seats.clear_alerts(tx, seat)
        return
    if row["availability"] == "paused":
        return
    if row["availability"] in UNSETTLED:
        if row["retired"] is None and unattended(row, grace, tx.machine_id) and fresh_sample(row, time.time()):
            stranded(tx, row, state)
        return
    if row["thread"] and (state in ("dormant", "waiting", "archived", "missing") or row["auto_memberships"] is not None):
        stranded(tx, row, row["restriction"] or state)
        return
    if row["retired"] is not None and clear_if_finished(tx, seat):
        return
    status = health(tx.db, seat, grace, machine=tx.machine_id, park_owner=tx.routing.park_owner)
    if status not in seats.STALL:
        seats.clear_alerts(tx, seat)
    elif tx.db.execute(
        "UPDATE seats SET deaf_since=? WHERE id=? AND deaf_since IS NULL",
        (time.time(), seat),
    ).rowcount:
        urgent = state == "dormant" or status == "gone"
        seats.state_alert(tx, row, seats.STALL[status] + seats.missing_link(tx.db, row),
                          stranded=urgent, action="reassign its work" if urgent else None)


def retire_idle(tx, seat, now):
    """Check dependencies and retire in one transaction, including old executions."""
    db = tx.db
    row = db.execute(
        """SELECT e.instance,s.execution,s.last_seen,t.thread,t.availability,t.refreshed_at,t.wake_error
           FROM seats s JOIN executions e ON e.id=s.execution LEFT JOIN threads t ON t.seat=s.id
           WHERE s.id=? AND s.retired IS NULL
           AND NOT EXISTS(SELECT 1 FROM seats c WHERE c.parent=s.id AND c.retired IS NULL)
           AND NOT EXISTS(SELECT 1 FROM assignments WHERE claimant=s.id AND status='claimed')
           AND NOT EXISTS(SELECT 1 FROM subscriptions WHERE seat=s.id)
           AND NOT EXISTS(SELECT 1 FROM executions x JOIN attempts a ON a.execution=x.id
                          WHERE x.seat=s.id AND (a.status IN ('started','uncertain') OR a.quarantine))
           AND NOT EXISTS(SELECT 1 FROM outbox o WHERE o.seat=s.id AND
                          (o.quarantine OR (o.stop IS NULL AND o.status NOT IN ('confirmed','rejected'))))
           AND NOT EXISTS(SELECT 1 FROM attempts a INDEXED BY unresolved CROSS JOIN outbox o
                          ON o.id=a.operation WHERE (a.status IN ('started','uncertain') OR a.quarantine)
                          AND a.execution IS NULL AND o.seat=s.id)""",
        (seat,),
    ).fetchone()
    if not row or held(row):
        return
    if tx.machine_id:
        # A batch retires several seats in one write. Read the machine records again for each.
        tx.machine_id.until = 0
    if claims.away(row, tx.machine_id):
        return
    if row["thread"]:
        if row["availability"] != "dormant" or not fresh_sample(row, now):
            return
    elif not seats.gone(row["instance"], tx.machine_id):
        return
    if live(db.execute("SELECT * FROM waits WHERE seat=?", (seat,)).fetchone()):
        return
    router.settle_notices(tx, seat)
    if db.execute(
        "SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL AND expires>? LIMIT 1",
        (seat, now),
    ).fetchone():
        return
    # Even an empty membership snapshot distinguishes automatic retirement.
    # Keep the execution pointer so the next process can find the route.
    seats.invalidate(tx, seat, row["execution"])
    db.execute(
        """UPDATE seats SET retired=?,retired_through=generation,
           counter=counter+1,delivered=delivered+1,
           auto_memberships=(SELECT json_group_array(json_array(board,lane)) FROM memberships WHERE seat=?)
           WHERE id=?""",
        (now, seat, seat),
    )
    db.execute("DELETE FROM memberships WHERE seat=?", (seat,))
    seats.clear_alerts(tx, seat, end_unknown=True, force=True)
    tx.event("seat.auto_retired", seat, seat=seat)
    return True


DUE = """SELECT id FROM seats INDEXED BY idle_probe WHERE retired IS NULL AND execution IS NOT NULL
         AND max(last_seen,probed)<=? ORDER BY max(last_seen,probed) LIMIT 8"""


def probe_idle(tx, now, grace):
    # Share the schedule across listeners. Recheck under the writer lock.
    if not tx.db.execute(
        "UPDATE maintenance SET probe_due=? WHERE probe_due<=?",
        (now + min(5, grace), now),
    ).rowcount:
        return
    for (seat,) in tx.db.execute(DUE, (now - grace,)).fetchall():
        tx.db.execute("UPDATE seats SET probed=? WHERE id=?", (now, seat))
        row = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
        if claims.away(row, tx.machine_id):
            continue
        if (claims.t3(row["provider"]) and fresh_sample(row, now)
                and can_wake(row, grace, tx.machine_id) and queue_unread(tx, row)):
            continue
        # A supervisor's last item may have been a child's alert. Recheck
        # here instead of propagating each recovery up the supervisor chain.
        if not retire_idle(tx, seat, now) and row["deaf_since"] is not None:
            if not row["restriction"] and not row["wake_error"]:
                clear_if_finished(tx, seat)


def duties(store, grace, *, foreground=False, serving=None):
    """Probe before writing. Skip idle work between scheduled batches."""
    router.deliver_directives(store)
    if claims.serving(store.machine_id) if serving is None else serving:
        machines.attend(store)
    now = time.time()
    if (
        not foreground
        and store.db.execute(
            "SELECT 1 FROM mail WHERE expired=0 AND closed_at IS NULL AND expires<=? LIMIT 1",
            (now,),
        ).fetchone()
    ):
        store.write(lambda tx: mail.expire(tx, now))
    # CROSS JOIN keeps the indexed work set first even with no planner stats.
    rows = store.db.execute(
        f"""WITH work(seat) AS (SELECT DISTINCT seat FROM ({WORK}))
        SELECT s.id,s.retired,s.last_seen,e.instance,t.provider,t.availability,t.refreshed_at,t.wake_error,
               w.process,w.deadline,w.boot FROM work
        CROSS JOIN seats s ON s.id=work.seat LEFT JOIN executions e ON e.id=s.execution
        LEFT JOIN waits w ON w.seat=s.id
        LEFT JOIN threads t ON t.seat=s.id
        WHERE s.role IS NOT NULL AND t.availability IS NOT 'working' AND t.availability IS NOT 'paused'
          AND s.last_seen<=? AND (s.retired IS NULL OR s.auto_memberships IS NOT NULL)
          AND (t.thread IS NULL OR t.availability IS NOT NULL) AND s.deaf_since IS NULL""",
        (now - grace, now, now - grace),
    )
    # Share dependencies only while this read cursor holds its snapshot.
    cache = {}
    for row in rows:
        if claims.away(row, store.machine_id):
            continue
        if row["availability"] in UNSETTLED and (
            not fresh_sample(row, now) or not unattended(row, grace, store.machine_id)
        ):
            continue
        if not live(row):
            if defer_dormant(store, row, grace, cache=cache):
                continue
            # A deferred seat keeps deaf_since unset. Keep scanning so it cannot
            # prevent the next seat's claims or questions from being supervised.
            if row["refreshed_at"] is not None and not fresh_sample(row, now):
                if defer_notices(store, row):
                    continue
            rows.close()
            store.write(lambda tx: supervise(tx, row["id"], grace))
            break
    if (
        store.db.execute("SELECT 1 FROM maintenance WHERE probe_due<=?", (now,)).fetchone()
        and store.db.execute(DUE, (now - grace,)).fetchone()
    ):
        store.write(lambda tx: probe_idle(tx, now, grace))

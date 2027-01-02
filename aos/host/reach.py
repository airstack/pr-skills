"""Detached project observations and synchronous, post-commit wake attempts."""

from collections import Counter
lazy import json
lazy import random
import time

from aos.sdk import WakeNotReserved, WakeUncertain
from aos.core import claims, seats, waits
from aos.core.store import Failure, uid
lazy from .poll import log_failure

BATCH = 128
MAX_SHOWS = 3
MAX_LISTS = 3
LIST_TIMEOUT = 20
LIST_RETRY = 600
BATCH_SECONDS = 45
ALERT = {"waiting", "archived", "missing"}
ARRIVAL = 120  # Seconds after the hold in which a slow provider could still deliver the message.
WAKE_TRIES = 2  # For the same unread item.
# Nothing wakes or supervises a seat without a role. Its thread is read only so that the seat can
# retire, which an open follow prevents.
# The poll time comes first, so that a thread of a project that is not due costs no further reads.
DUE = f"""SELECT t.*,s.execution,s.last_seen,e.instance,
         ({claims.t3_sql("t.provider")} AND s.role IS NOT NULL AND json_extract(e.dispatch,'$.requested') IS NULL
          AND CASE WHEN json_valid(e.instance) THEN json_extract(e.instance,'$[4]')='' ELSE 0 END) AS unobserved,
         w.process,w.boot,w.deadline,p.delay,
         EXISTS(SELECT 1 FROM assignments a WHERE a.claimant=t.seat AND a.status='claimed'
                AND s.retired IS NULL) AS claimed,
         EXISTS(SELECT 1 FROM current_obligations o WHERE o.seat=t.seat
                AND o.closed IS NULL AND o.expires>unixepoch()) AS pending
         FROM threads t LEFT JOIN thread_polls p ON p.provider=t.provider AND p.project=t.project
         JOIN seats s ON s.id=t.seat JOIN executions e ON e.id=s.execution
         LEFT JOIN waits w ON w.seat=t.seat
         WHERE (s.role IS NOT NULL OR (s.retired IS NULL
                AND NOT EXISTS(SELECT 1 FROM subscriptions u WHERE u.seat=s.id)))
         AND (? OR t.refreshed_at IS NULL OR coalesce(p.due,0)<=?)
         AND (s.last_seen<=? OR (? AND unobserved)) AND t.availability IS NOT 'missing'"""
# Claimed work goes first. Then the active seat with the oldest read goes first, if that read is over 10 minutes old.
# Otherwise a few seats with old mail take every individual read, and the seat can never retire.
# Rotate individual reads by age while a list is unavailable.
PRIORITY = """ ORDER BY claimed DESC,
          CASE WHEN NOT claimed AND s.retired IS NULL AND coalesce(t.refreshed_at,0)<unixepoch()-600
               THEN coalesce(t.refreshed_at,0) ELSE unixepoch() END,
          CASE WHEN claimed OR EXISTS(SELECT 1 FROM leases WHERE kind='list:'||t.provider AND key=t.project
                           AND boot=? AND until>?) THEN coalesce(t.refreshed_at,0) ELSE 0 END,
          unobserved DESC, t.refreshed_at IS NULL DESC,
          pending DESC,
          s.retired IS NOT NULL, t.availability IS 'working' DESC,
          t.refreshed_at, s.parent IS NULL, s.last_seen, s.number"""


def candidates(db, adapter, grace, routes, machine, *, force=False, deadline=None):
    """Use the same local eligibility check before launch and in the worker."""
    now = time.time()
    query = DUE + (PRIORITY if deadline is not None else "")
    params = (force, now, now - grace, force)
    if deadline is not None:
        params += (claims.BOOT, time.monotonic())
    for row in db.execute(query, params):
        if deadline is not None and time.monotonic() >= deadline:
            break
        if row["process"] and waits.live(row) or claims.away(row, machine, sample=False):
            continue
        provider = row["provider"]
        if provider not in routes:
            routes[provider] = adapter.for_provider(provider)
        if routes[provider] is not None:
            yield dict(row, capture_only=row["last_seen"] > now - grace)


def due(db, adapter, grace, machine=None, *, force=False):
    if db.execute(
        """SELECT 1 FROM leases WHERE kind='observe' AND key='threads'
           AND boot=? AND until>?""", (claims.BOOT, time.monotonic())
    ).fetchone():
        return False
    return next(candidates(db, adapter, grace, {}, machine, force=force), None) is not None


def record(tx, row, state, started, adapter, *, discover=False, deferred=False):
    """Fence late samples against rebinding, newer observations and activity."""
    availability = state.get("availability")
    restriction = adapter.reason(availability) if availability in ALERT else state.get("restriction")
    return tx.db.execute(
        """UPDATE threads SET status=?,settled=?,settled_at=?,archived=?,active_run=?,
            refreshed_at=?,hint=?,availability=?,restriction=?,project=coalesce(?,project)
            WHERE seat=? AND provider=? AND thread=? AND (refreshed_at IS NULL OR refreshed_at<=?)
            AND EXISTS (SELECT 1 FROM seats WHERE id=? AND execution=? AND last_seen<=?)""",
        (state.get("status", "unknown"), state.get("settled"), state.get("settled_at"),
         state.get("archived"), state.get("active_run"),
         row["refreshed_at"] if deferred else started, adapter.hint(row["thread"]),
         availability, restriction, state.get("project") if discover else None,
         row["seat"], row["provider"], row["thread"], started, row["seat"], row["execution"], started),
    ).rowcount


def uncertain(tx, seat, boot, until):
    if claims.seat_away(tx.db, seat, tx.machine_id, sample=False):
        # The hold stays until the machine returns. The first read after that comes here again.
        return
    if tx.db.execute("""UPDATE threads SET wake_error='uncertain' WHERE seat=?
                       AND wake_boot=? AND wake_until=? AND wake_error='pending'""",
                     (seat, boot, until)).rowcount:
        row = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
        waits.stranded(tx, row, uncertain=True)


def recover(tx, seat):
    hold = tx.db.execute("""SELECT wake_boot,wake_until FROM threads WHERE seat=? AND wake_error='pending'
                          AND (wake_boot!=? OR wake_until<?)""", (seat, claims.BOOT, time.monotonic())).fetchone()
    if hold:
        uncertain(tx, seat, *hold)


# Uncertain wakes that a read can settle now. After a reboot, the clock starts at zero, so the time since the boot counts.
LOST = """SELECT l.key,l.holder FROM leases l JOIN threads t ON t.seat=l.key
          WHERE l.kind='wake-run' AND t.wake_error='uncertain' AND l.boot=t.wake_boot AND l.until=t.wake_until
          AND :now>=:arrival+CASE WHEN l.boot=:boot THEN l.until ELSE 0 END"""


def settle_absent(tx, seat, run, sampled):
    """End an uncertain wake if a later read proves that the message did not arrive.

    A message unsettles the thread and starts a run. The caller saw a settled thread. The same latest
    run as before the send is the proof. Without it the hold stays.
    """
    saved = tx.db.execute(LOST + " AND l.key=:seat",
                          dict(boot=sampled[0], now=sampled[1], arrival=ARRIVAL, seat=seat)).fetchone()
    if not run or not saved:
        return
    previous, before, through, tries = json.loads(saved["holder"])
    if run != previous:
        # Another run started, so no later read can prove the loss.
        tx.db.execute("DELETE FROM leases WHERE kind='wake-run' AND key=?", (seat,))
        return
    tx.db.execute("UPDATE threads SET wake_error=NULL WHERE seat=?", (seat,))
    seats.clear_alerts(tx, seat, force=True)
    if tries < WAKE_TRIES:
        # The unread item can wake the seat again.
        tx.db.execute("UPDATE leases SET holder=? WHERE kind='wake-through' AND key=? AND CAST(holder AS INTEGER)=?",
                      (before, seat, through))
    return True


def apply_sample(tx, lease, adapter, row, state, started, sampled, grace, *, deferred=False):
    if claims.away(row, tx.machine_id, sample=False):
        return
    recover(tx, row["seat"])
    lease.check(tx.db)
    capture_only = "capture_only" in row.keys() and row["capture_only"]
    if not capture_only and not record(tx, row, state, started, adapter, discover=True, deferred=deferred):
        return
    if claims.t3(row["provider"]) and state.get("launch"):
        try:
            from aos.core.dispatch import observe
            observe(tx, row, state["launch"], started)
        except Exception:
            pass
    if capture_only:
        return
    seat = row["seat"]
    current = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    if current["process"] and waits.live(current):
        return
    absent = False
    if (not deferred and current["availability"] == "dormant" and current["wake_error"] == "uncertain"
            and not claims.away(current, tx.machine_id)):
        absent = settle_absent(tx, seat, state.get("latest_run"), sampled)
        current = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    availability = current["availability"]
    if waits.refresh_failed(current):
        # One failed read is not an outage. Warn when the state was unknown before it too.
        if not deferred and waits.refresh_failed(row):
            waits.warn_unknown(tx, current)
    elif availability == "working":
        tx.db.execute("""UPDATE threads SET wake_error=NULL WHERE seat=? AND
                      (wake_error NOT IN ('pending','uncertain') OR wake_boot!=? OR wake_until<?)""",
                      (seat, *sampled))
        seats.clear_alerts(tx, seat)
    elif availability in ALERT:
        waits.stranded(tx, current, current["restriction"])
    elif (not deferred and claims.t3(current["provider"]) and waits.can_wake(current, grace, tx.machine_id)
          and waits.queue_unread(tx, current)):
        return
    elif availability in waits.UNSETTLED:
        waits.supervise(tx, seat, grace)
    elif absent:
        # No other wake follows. Tell the supervisor, also if the seat retired by itself with open mail.
        waits.stranded(tx, current, lost=True)
    elif availability == "dormant" and not current["retired"]:
        if not waits.retire_idle(tx, seat, time.time()):
            waits.stranded(tx, current)


def refresh(store, adapter, grace, *, force=False, started_at=None):
    """Discover projects from individual observations and share each listing."""
    deadline = (started_at or time.monotonic()) + BATCH_SECONDS - 2
    started = time.time()
    routes, hub, others = {}, [], []
    # Without other machines, a full hub batch ends the search.
    serving = claims.serving(store.machine_id)
    rows = candidates(store.db, adapter, grace, routes, store.machine_id, force=force, deadline=deadline)
    try:
        for row in rows:
            group = others if claims.remote(row["provider"]) else hub
            if len(group) < BATCH:
                group.append(row)
            if len(hub) >= BATCH and (not serving or len(others) >= BATCH):
                break
    finally:
        rows.close()
    if not hub and not others:
        return
    # Give claims the first two reads and leave one for the oldest other seat.
    for group in (hub, others):
        if len(group) >= MAX_SHOWS and group[MAX_SHOWS - 1]["claimed"]:
            for i, row in enumerate(group):
                if not row["claimed"]:
                    group.insert(MAX_SHOWS - 1, group.pop(i))
                    break
    # Reads over the network come last, so that they never delay the threads of this machine.
    batch = hub + others
    lease = store.write(lambda tx: claims.acquire(tx, "observe", "threads", uid(), BATCH_SECONDS))
    if not lease:
        return
    try:
        maintain_until = min(deadline - 5, time.monotonic() + 15)
        for route in routes.values():
            if route is not None and time.monotonic() < maintain_until:
                route.maintain(maintain_until)
        sample_batch(store, lease, routes, batch, started, deadline, grace)
    finally:
        store.write(lambda tx: lease.renew(tx.db, 0))


def sample_batch(store, lease, routes, batch, started, deadline, grace):
    sampled = claims.BOOT, time.monotonic()
    # Threads of other machines have their own limits.
    shows = Counter()
    listed = {}
    delays = {}
    failed = {}

    def schedule(tx, key, delay):
        lease.check(tx.db)
        tx.db.execute(
            "INSERT OR REPLACE INTO thread_polls VALUES(?,?,?,?)",
            (*key, time.time() + delay, delay),
        )

    def failure(reason):
        message = f"refresh failed ({reason})"
        log_failure(store.root, "threads", message)
        return {"restriction": message}

    def observe(adapter, row):
        away = claims.remote(row["provider"])
        left = deadline - time.monotonic()
        if left <= 0 or row["seat"] != lost and shows[away] >= MAX_SHOWS:
            return
        shows[away] += row["seat"] != lost
        try:
            return adapter.observe(row["thread"], min(4, left))
        except (ValueError, TimeoutError) as exc:
            return failure(getattr(exc, "diagnostic", "observation unavailable"))

    def listing(key):
        provider, project = key
        left = deadline - time.monotonic()
        if key in listed or key in failed or left <= 0:
            return
        kind = "list:" + provider
        if (claims.t3(provider) and store.db.execute(
            "SELECT 1 FROM leases WHERE kind=? AND key=? AND boot=? AND until>?",
            (kind, project, claims.BOOT, time.monotonic())
        ).fetchone() and not routes[provider].threads.using_mcp()):
            failed[key] = {"restriction": "refresh failed (T3 list paused)"}
            return
        if sum(claims.remote(name) == claims.remote(provider) for name, _ in listed) >= MAX_LISTS:
            return
        # Charge before the expensive call, including on worker failure.
        store.write(lambda tx: schedule(tx, key, 60))
        try:
            listed[key] = routes[provider].summaries(project, min(LIST_TIMEOUT, left))
        except (ValueError, TimeoutError) as exc:
            reason = getattr(exc, "diagnostic", "listing unavailable")
            if claims.t3(provider) and left >= LIST_TIMEOUT and reason == "T3 list timed out":
                store.write(lambda tx: claims.acquire(tx, kind, project, uid(), LIST_RETRY))
            listed[key] = {}
            failed[key] = failure(reason)

    # A listing has no run. Settle one uncertain wake per round with an individual read of its own, outside the limit.
    # Choose by chance, so that a read that fails each time cannot keep out the others.
    lost = {row["key"] for row in store.db.execute(LOST, dict(boot=sampled[0], now=sampled[1], arrival=ARRIVAL))}
    lost = [row["seat"] for row in batch if row["seat"] in lost]
    lost = random.choice(lost) if lost else None
    unknown = Counter(row["provider"] for row in batch if not row["project"])
    for row in batch:
        if time.monotonic() >= deadline:
            break
        provider, project, thread = row["provider"], row["project"], row["thread"]
        adapter = routes[provider]
        state = None
        if project:
            key = provider, project
            listing(key)
            if key not in listed and key not in failed:
                continue
            state = listed.get(key, {}).get(thread)
        else:
            unknown[provider] -= 1
            # A list can cover only peers of the same provider.
            for (owner, name), summaries in listed.items():
                if owner == provider and thread in summaries:
                    project = name
                    state = summaries[thread]
                    break
        settles = row["seat"] == lost and state and state.get("availability") == "dormant" and not state.get("latest_run")
        if settles or row["unobserved"] and state and "launch" not in state and "error" not in state:
            detail = observe(adapter, row)
            if settles and detail and "availability" in detail:
                state = detail
            elif detail and "launch" in detail:
                state = dict(state, launch=detail["launch"])
        deferred = False
        if state is None:
            state = observe(adapter, row)
            if state is None:
                # Invalidate stale evidence without moving an unread seat to the back.
                state = failed.get((provider, project))
                if not state or ((provider, project) not in listed and row["availability"] is not None):
                    continue
                deferred = True
        project = state.get("project", project)
        if "error" in state:
            state = failure(state["error"])
        if project:
            state = dict(state, project=project)
        store.write(lambda tx: apply_sample(tx, lease, adapter, row, state, started, sampled, grace, deferred=deferred))
        changed = any(row[key] != state.get(key) for key in ("availability", "active_run", "settled_at", "archived"))
        key = provider, project
        active = state.get("availability") == "working" or row["pending"] or key in failed
        delay = 60 if changed or active else min(600, 2 * (row["delay"] or 30))
        delays[key] = min(delays.get(key, delay), delay)
        if not row["project"] and project and unknown[provider]:
            listing(key)

    for key, delay in delays.items():
        store.write(lambda tx: schedule(tx, key, delay))


def target(db, seat, sender, grace, machine):
    row = db.execute("SELECT *,id AS seat FROM presence WHERE id=? AND role IS NOT NULL", (seat,)).fetchone()
    if not row or not row["thread"] or (row["provider"], row["thread"]) == sender:
        return
    if claims.away(row, machine):
        return
    if waits.held(row) or row["availability"] in ALERT:
        return row
    active = row["retired"] is None or row["auto_memberships"] is not None
    if active and waits.refresh_failed(row) and waits.unattended(row, 0, machine):
        return row
    if row["availability"] in waits.UNSETTLED:
        if active and not (row["process"] and waits.live(row)):
            return row
        return
    if row["availability"] in ("working", "paused"):
        return
    if row["auto_memberships"] is not None or waits.reachability(row, grace, machine) == "dormant":
        return row


LATER = "AOS wakes it when its thread is idle"


def hint(adapter, row, machine):
    return claims.hint(row, machine, adapter.hint(row["thread"]))


def standing(row, sender, adapter, grace, wake, why, machine):
    """What the sender learns about a recipient without a wake attempt. Stored state only."""
    alias, now = row["alias"], time.time()
    if away := waits.away(row, machine):
        return "not woken", f"{alias} · not woken · {away}"
    if row["process"] and waits.live(row):
        return "listening", alias
    fresh = row["thread"] and waits.fresh_sample(row, now)
    if row["retired"] is not None and row["auto_memberships"] is None:
        reason = "retired"
    elif not row["role"]:
        reason = "no role yet"
    elif row["thread"] and (row["provider"], row["thread"]) == sender:
        reason = "it shares your thread"
    elif row["availability"] == "working" if fresh else now - (row["last_seen"] or 0) < grace:
        return "busy", alias
    elif not row["thread"]:
        reason = "no thread to wake"
    elif adapter is None:
        reason = f"thread provider unavailable ({row['provider']})"
    else:
        known = fresh and row["availability"]
        if why:
            reason = why
        elif wake == "off":
            reason = "wake off"
        elif known and known != "dormant":
            reason = adapter.reason(known)
        else:
            reason = LATER if known else "state unknown · " + LATER
        if not reason.endswith(LATER) and known not in ("archived", "missing"):
            reason += " · " + hint(adapter, row, machine)
    return "not woken", f"{alias} · not woken · {reason}"


def blocked(row, grace, machine):
    """Whether the stored state already rules out a wake."""
    availability = row["availability"]
    return availability in ALERT or availability in waits.UNSETTLED and not (
        availability == "idle-unsettled" and waits.unattended(row, grace, machine)
    )


def reserve(tx, expected, sender, grace, seconds):
    seat = expected["seat"]
    row = target(tx.db, seat, sender, grace, tx.machine_id)
    if not row or any(row[k] != expected[k] for k in ("execution", "provider", "thread")):
        return
    if waits.held(row):
        recover(tx, seat)
        return row, 0, None
    if blocked(row, grace, tx.machine_id):
        return
    count = tx.db.execute(
        "SELECT count(*) FROM current_obligations WHERE seat=? AND closed IS NULL AND expires>?",
        (seat, time.time()),
    ).fetchone()[0]
    if count:
        through = waits.unread(tx.db, seat)
        if claims.t3(row["provider"]) and not through:
            return
        row = dict(row, through=through)
        lease = claims.acquire(tx, "wake", seat, uid(), max(30, seconds + 6))
        if lease:
            tx.db.execute("UPDATE threads SET wake_error='pending',wake_boot=?,wake_until=? WHERE seat=?",
                          (claims.BOOT, lease.until, seat))
        return row, count, lease


def before_send(tx, lease, row, grace, *, unsettled=False, run=None, latest=float("inf")):
    """Reserve the attempt. None means that the time to verify it is no longer enough."""
    try:
        lease.check(tx.db)
    except Failure:
        return False
    current = tx.db.execute("""SELECT * FROM presence WHERE id=? AND execution=? AND provider=? AND thread=?
                             AND wake_error='pending' AND wake_boot=? AND wake_until=? AND wake_until>=?""",
                             (row["seat"], row["execution"], row["provider"], row["thread"], claims.BOOT,
                              lease.until, time.monotonic() + 2)).fetchone()
    if not current or claims.away(current, tx.machine_id, sample=False):
        return False
    if unsettled and not waits.unattended(current, grace, tx.machine_id):
        return False
    if time.monotonic() > latest:
        # This write can wait for the database. Nothing is marked, so a later wake can try again.
        return
    save_run(tx, lease, row, run)
    mark_attempt(tx, row)
    return True


def save_run(tx, lease, row, run):
    """Keep what `settle_absent` needs, before the message can leave."""
    through = row["through"] or 0
    held = dict(tx.db.execute("SELECT kind,holder FROM leases WHERE kind IN ('wake-run','wake-through') AND key=?",
                              (row["seat"],)).fetchall())
    last = json.loads(held["wake-run"]) if "wake-run" in held else None
    tries = last[3] + 1 if last and last[2] == through else 1
    tx.db.execute("INSERT OR REPLACE INTO leases VALUES('wake-run',?,?,?,?,1)",
                  (row["seat"], json.dumps([run, int(held.get("wake-through", 0)), through, tries]),
                   claims.BOOT, lease.until))


def mark_attempt(tx, row):
    # One high-water mark per seat survives expired wake leases and restarts.
    if row["through"]:
        tx.db.execute(
            """INSERT INTO leases VALUES('wake-through',?,?,?,0,1)
               ON CONFLICT(kind,key) DO UPDATE SET holder=max(CAST(holder AS INTEGER),?)""",
            (row["seat"], row["through"], claims.BOOT, row["through"]),
        )


def finish(tx, lease, error):
    if claims.seat_away(tx.db, lease.key, tx.machine_id, sample=False):
        # The hold stays, whatever the attempt learned. After the return it becomes uncertain.
        return
    if error == "uncertain":
        uncertain(tx, lease.key, claims.BOOT, lease.until)
        return
    # Only late proof for this exact attempt resolves an uncertain wake.
    for prior in ("pending", "uncertain"):
        if tx.db.execute(
            """UPDATE threads SET wake_error=? WHERE seat=? AND wake_boot=? AND wake_until=?
               AND wake_error=?""", (error, lease.key, claims.BOOT, lease.until, prior)
        ).rowcount:
            if prior == "uncertain":
                seats.clear_alerts(tx, lease.key, force=True)
            return


def record_wake(tx, lease, row, adapter, started, state, error, verified):
    lease.check(tx.db)
    if not verified and error != "uncertain":
        # No message was dispatched. A later event can try immediately.
        lease.renew(tx.db, 0)
    seat = row["seat"]
    if claims.away(row, tx.machine_id, sample=False):
        return
    if state and not record(tx, row, state, started, adapter):
        return
    current = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    if current["execution"] != row["execution"] or current["last_seen"] > started:
        return
    if verified:
        seats.clear_alerts(tx, seat)
    elif error and error != "uncertain":
        mark_attempt(tx, row)
        waits.stranded(tx, current, f"not delivered · wake failed ({error})")
    elif current["availability"] in ALERT:
        waits.stranded(tx, current, current["restriction"])


def skipped(adapter, row, availability, machine):
    if waits.held(row):
        return f"{row['alias']} · not woken · earlier wake uncertain · check the thread"
    text = f"{row['alias']} · not woken · {adapter.reason(availability)}"
    if availability not in ("archived", "missing"):
        text += " · " + hint(adapter, row, machine)
    return text


def attempt(store, adapter, row, count, lease, runtime, deadline, grace):
    thread, alias = row["thread"], row["alias"]
    machine = store.machine_id
    contact = hint(adapter, row, machine)
    if waits.held(row):
        return skipped(adapter, row, None, machine)
    if claims.remote(row["provider"]):
        adapter.threads.transport.execution = row["execution"]
    if not lease:
        if row["wake_error"]:
            return f"{alias} · not delivered · wake failed ({row['wake_error']}) · {contact}"
        return f"{alias} · wake already requested · {contact}"
    started = time.time()
    state, error, verified = None, None, False
    try:
        if runtime["wake"] == "off":
            raise ValueError("wake off")
        end, seconds = min(deadline, lease.until), runtime["wake_verify_seconds"]

        def gate(unsettled=False, run=None):
            allowed = store.write(lambda tx: before_send(tx, lease, row, grace, unsettled=unsettled, run=run,
                                                         latest=end - seconds))
            if allowed is None:
                raise TimeoutError("wake budget")
            return allowed
        state, text = adapter.wake(thread, alias, count, end, seconds, gate)
        verified = text is not None
        if not verified:
            text = skipped(adapter, row, state["availability"], machine)
    except Failure:
        store.write(lambda tx: finish(tx, lease, None))
        raise
    except WakeNotReserved:
        text = f"{alias} · not woken · wake not reserved"
    except WakeUncertain:
        error = "uncertain"
        text = f"{alias} · wake uncertain · check the thread"
    except TimeoutError:
        text = f"{alias} · not woken · wake budget · {contact}"
    except ValueError as exc:
        error = str(exc)
        text = f"{alias} · not delivered · wake failed ({error}) · {contact}"
    store.write(lambda tx: finish(tx, lease, error))
    try:
        store.write(lambda tx: record_wake(tx, lease, row, adapter, started, state, error, verified))
    except Failure as exc:
        if exc.code != "FENCED":
            raise
    return text


def deliver(store, layers, sender=None, *, raw=False):
    """Wake the targets one after another. Return one line per result, or with `raw` every text and the quiet names."""
    harness = layers.providers[layers.providers.slots["harness"]]
    if sender is None:
        sender = harness.thread_provider, harness.current_thread()
    runtime = layers["runtime"]
    seconds = runtime["wake_verify_seconds"]
    if store.wake_targets and store.wake_deadline is None:
        store.wake_deadline = time.monotonic() + seconds + 5
    grace = layers["machine"]["listener_grace"]
    receipts = []
    # Include supervisor alerts generated by this delivery, at most once per seat.
    visited = set()
    told, store.told = store.told, {}
    quiet = dict(listening=[], busy=[])

    def explain(seat, why):
        if seat not in told:
            return
        row = store.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
        adapter = harness.for_provider(row["provider"], wake=True) if row["thread"] else None
        kind, text = standing(row, sender, adapter, grace, runtime["wake"], why, store.machine_id)
        quiet.get(kind, receipts).append(text)

    while store.wake_targets:
        seat = store.wake_targets.pop()
        if seat in visited:
            continue
        visited.add(seat)
        row = target(store.db, seat, sender, grace, store.machine_id)
        if not row:
            explain(seat, None)
            continue
        adapter = harness.for_provider(row["provider"], wake=True)
        if adapter is None:
            receipts.append(f"{row['alias']} · not woken · thread provider unavailable ({row['provider']})")
            continue
        if waits.held(row):
            try:
                store.write(lambda tx: recover(tx, seat))
                receipts.append(skipped(adapter, row, None, store.machine_id))
            except Failure as exc:
                receipts.append(f"{row['alias']} · wake state unavailable ({exc.code})")
            continue
        if blocked(row, grace, store.machine_id):
            receipts.append(skipped(adapter, row, row["availability"], store.machine_id))
            continue
        # A wake without its full time to verify could end as uncertain for that reason alone.
        if store.wake_deadline - time.monotonic() < seconds:
            receipts.append(f"{row['alias']} · not woken · wake budget · {hint(adapter, row, store.machine_id)}")
            continue
        try:
            reserved = store.write(lambda tx: reserve(tx, row, sender, grace, seconds))
            if reserved:
                receipts.append(attempt(store, adapter, *reserved, runtime, store.wake_deadline, grace))
        except Failure as exc:
            receipts.append(f"{row['alias']} · wake state unavailable ({exc.code})")
            continue
        if not reserved:
            explain(seat, "its state changed before the wake")
    for seat, why in told.items():
        if seat not in visited:
            explain(seat, why)
    if raw:
        return receipts, quiet
    # Name recipients with the same result together.
    results, same = [], {}
    join = lambda names: ", ".join(sorted(names, key=lambda alias: int(alias.rpartition("-")[2])))
    for text in receipts:
        alias, _, reason = text.partition(" · ")
        if not alias.startswith("@") or not reason:
            results.append(text)
        else:
            same.setdefault(reason, []).append(alias)
    results.extend(f"{join(names)} · {reason}" for reason, names in same.items())
    results.extend(f"{kind} {join(names)}" for kind, names in quiet.items() if names)
    return results

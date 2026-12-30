import time
lazy from aos.core import machines


def counter(store, seat):
    return store.db.execute("SELECT counter FROM seats WHERE id=?", (seat,)).fetchone()[
        0
    ]


def open_work(store, seat, *, listening):
    pending = store.db.execute(
        "SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL AND (opened IS NOT NULL OR acknowledged IS NULL) LIMIT 1",
        (seat,),
    ).fetchone()
    if pending and not listening:
        return "open work, no waiter"
    return "open work" if pending else "quiet"


def wait(
    store, seat, seen, deadline, duty=None, interval=0.250, *, observe=None, cancel=None
):
    while True:
        value = counter(store, seat)
        checked = time.monotonic()
        if observe:
            observe(checked)
        if value != seen or checked >= deadline or (cancel and cancel()):
            return value
        if duty:
            duty()
        time.sleep(max(0, min(checked + interval, deadline) - time.monotonic()))


def listen(store, ticket, duties, interval, instance):
    """Rescan on changes, validate both tokens even if the counter is quiet."""
    from aos.core import claims, seats, waits
    from aos.core.store import Failure

    batch_end = None
    seat = ticket.owner.seat
    seen = None
    pending = 0
    far = instance.key if instance.remote else None
    while True:
        if seats.gone(far, store.machine_id) if far else claims.gone(instance.process):
            raise Failure("FENCED", message=seats.fenced(store.db, seat))
        duties.tick()
        with store.read() as db:
            ticket.check(db)
            current = counter(store, seat)
            if current != seen:
                pending = waits.pending(db, seat)
                seen = current
        now = time.monotonic()
        if pending and batch_end is None:
            batch_end = min(ticket.deadline, now + ticket.batch)
        if not pending:
            batch_end = None
        end = batch_end if batch_end is not None else ticket.deadline
        if pending == 2 or now >= end:
            try:
                page = store.write(lambda tx: waits.finish(tx, ticket), actor=seat)
            except Failure as error:
                if error.code not in ("BUDGET", "STATE_BUSY"):
                    raise
                time.sleep(min(0.025, interval))
                continue
            if page:
                role = ticket.owner.check(store.db)["role"]
                if role in store.routing.scope_roles.values():
                    grace = duties.host.layers["machine"]["listener_grace"]
                    unreachable = False
                    for row in store.db.execute(
                        """SELECT * FROM presence WHERE id!=? AND role IS NOT NULL
                           AND (retired IS NULL OR (auto_memberships IS NOT NULL AND EXISTS(
                               SELECT 1 FROM current_obligations o WHERE o.seat=presence.id
                               AND o.closed IS NULL AND o.expires>?)))
                           AND (? OR parent=?) ORDER BY number""",
                        (seat, time.time(), role == store.routing.supervisor, seat),
                    ):
                        state = waits.reachability(row, grace, store.machine_id)
                        if state == "unreachable":
                            unreachable = True
                            continue
                        if state in ("working", "listening") or row["availability"] == "working":
                            continue
                        # A paused thread waits on something T3 tracks. Its own active parent sees it.
                        if state == "paused" and row["parent"] != seat and store.db.execute(
                            "SELECT 1 FROM seats WHERE id=? AND retired IS NULL", (row["parent"],)
                        ).fetchone():
                            continue
                        description = waits.describe(
                            row, grace, store.machine_id, show_thread=row["parent"] == seat,
                            parking=waits.parked(store.db, row, store.routing.park_owner),
                        )
                        page.lines.append(f"{row['alias']} · {description}")
                    if unreachable:
                        page.lines.extend(machines.summary(store.db, store.machine_id))
                return page
            seen = batch_end = None
            continue
        time.sleep(min(interval, end - now))

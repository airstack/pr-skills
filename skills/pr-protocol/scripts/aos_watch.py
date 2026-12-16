#!/usr/bin/env python3
"""aos watch: one shadow collector per fleet, seat waits, receipts, quiet periods and the director switch.

    start --shadow                     run the collector in the foreground (bound director or queue root)
    status                             seatless and read-only: mode, generation, heartbeat, sources, gaps
    wait [--max-m M]                   the bound execution waits for its pending batch (enabled seats only)
    wait --via-parent                  register the parent as transport, then end the turn (no background)
    wait --forward [--max-m M]         forward-only wait of an unsubscribed parent for its subscribed children
    fetch TOKEN                        print the current batch after a forwarded pointer
    ack TOKEN                          accept the exact delivered batch after reconciliation
    stop [--operator]                  fence the generation, then let the collector exit
    enable --seat ID --execution ID --operator (--pilot | --parity)
    disable --seat ID --execution ID --operator
    quiet on --minutes N | quiet off | quiet status    [--operator]
    switch                             the independent director switch: seatless
    report [--hours H]                 seatless and read-only: shadow evidence by role (1-168 hours)

Exit 0: done, a wake or a valid state. 6: the collector stopped on a signal. 1: STOP or refusal (`REFUSED|…`, `WATCH-BUSY|…`, `WAIT|fallback|…`).
2: INSTRUMENT (`INSTRUMENT|…`, `WAIT|degraded|…`): restore the existing wait.
"""

from __future__ import annotations

import argparse
import os
import secrets
import signal
import sys
import threading
import time
from pathlib import Path

import aos_binding as binding
import aos_env
import aos_receivers as receivers
import aos_state as state
import aos_watch_engine as engine
import aos_watch_metrics as metrics
import aos_watch_sources as sources
import aos_watch_store as store
from aos_state import Refused

SCHEDULERS = ("pr-director",)


def wall() -> float:
    return time.time()


def primary_checkout() -> bool:
    here = Path.cwd()
    root = aos_env.checkout_root(here)
    return root is not None and aos_env.primary_root(here) == root


def operator(args) -> bool:
    """A confirmed primary operator: an explicit flag, the primary checkout and no seat exports."""
    if not getattr(args, "operator", False):
        return False
    if os.environ.get("AOS_AGENT") or os.environ.get("AOS_EXECUTION"):
        raise Refused("operator commands run without seat exports")
    if not primary_checkout():
        raise Refused("run operator changes in the primary checkout")
    return True


def scheduler(data, seat) -> bool:
    if seat["skill"] in SCHEDULERS:
        return True
    return seat["skill"] == "pr-coordinator" and data.get("roots", {}).get(seat["id"], {}).get("kind") == "queue"


# --- start and stop -------------------------------------------------------


def start(args, clock=None, forge=None, out=None) -> int:
    if not args.shadow:
        raise Refused("only shadow collection is available: add --shadow")
    if not state.managed():
        raise Refused("setup required")
    if not primary_checkout():
        raise Refused("run the collector in the primary checkout")
    data = state.read()
    seat, run = binding.resolve(data, write=True)
    if not scheduler(data, seat):
        raise Refused("a director or queue root supervises the collector")
    lock = store.try_lock(store.collector_lock())
    if lock is None:
        w = store.section(data) or {}
        age = store.heartbeat_age(data, wall())
        print(f"WATCH-BUSY|generation={w.get('generation', 0)}|heartbeat_s={'none' if age is None else int(age)}")
        return 1
    try:
        clock = clock or engine.Clock()
        with state.transaction() as d:
            seat, run = binding.resolve(d, write=True)
            w = store.section(d) or store.initialize(d)
            with store.database(d) as db:
                now = clock.now()
                number = store.begin_generation(d, db, now, seat["id"], run["id"])
                # Recover before the new generation runs: invalid tokens fenced, pending reasons kept.
                for b in db.execute("SELECT seat,execution FROM batch WHERE state='open'").fetchall():
                    s = d["seats"].get(b["seat"])
                    r = s and binding.active(s)
                    if not r or r["id"] != b["execution"] or not store.subscription(d, b["seat"], b["execution"]):
                        store.fence_seat(d, db, now, b["seat"], b["execution"])
            w.update(mode="shadow", generation=number, supervisor=dict(seat=seat["id"], execution=run["id"]))
        instance = secrets.token_hex(16)
        store.write_heartbeat(number, instance, clock.now())
        repository = d["repository"]
        collector = engine.Collector(
            number, instance, (seat["id"], run["id"]), clock, forge or sources.GhForge(repository), out
        )
        if getattr(clock, "real", False) and threading.current_thread() is threading.main_thread():
            for name in ("SIGTERM", "SIGHUP"):
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), stopped)
        return collector.run(getattr(args, "max_steps", None))
    finally:
        os.close(lock)


def stopped(signum, _frame):
    """Release the lock through the normal exit path. The generation stays until a successor fences it."""
    print(f"WATCH-STOPPED|signal={signum}", flush=True)
    raise SystemExit(6)


def stop(args) -> int:
    with state.transaction() as d:
        w = store.section(d)
        if not w or w.get("mode") != "shadow":
            print(f"WATCH-STOPPED|none|generation={(w or {}).get('generation', 0)}")
            return 0
        if not operator(args):
            seat, run = binding.resolve(d, write=True)
            sup = w.get("supervisor") or {}
            if (seat["id"], run["id"]) != (sup.get("seat"), sup.get("execution")):
                raise Refused("only the bound supervisor or a confirmed primary operator stops the collector")
        with store.database(d) as db:
            store.fence_generation(db, wall(), w["generation"], "stopped")
        w.update(mode="off", supervisor=None)
        number = w["generation"]
    released = False
    for _ in range(50):
        if not store.held(store.collector_lock()):
            released = True
            break
        time.sleep(0.2)
    print(f"WATCH-STOPPED|generation={number}|released={'yes' if released else 'no'}")
    return 0


# --- status and the switch ------------------------------------------------


def status(args, now=None) -> int:
    now = wall() if now is None else now
    if not state.managed():
        print("WATCH|mode=off|generation=0|heartbeat_s=none|state=unmanaged")
        return 0
    with store.locked() as data:
        w = store.section(data)
        if w is None:
            if store.db_path().exists():
                print("WATCH|mode=unknown|generation=0|heartbeat_s=none|state=degraded")
                return 2
            print("WATCH|mode=off|generation=0|heartbeat_s=none|state=none")
            return 0
        age = store.heartbeat_age(data, now)
        try:
            with store.database(data, write=False) as db:
                live = store.generation_live(data, db, w["generation"])
                gaps = (store.cursor(db, "pr") or {}).get("retry", [])
                health = [dict(r) for r in db.execute("SELECT * FROM health ORDER BY source")]
                # Delivery age covers enabled seats only. Shadow reasons are hypothetical and wake no one.
                enabled = sorted((w.get("subscriptions") or {}).keys())
                oldest = db.execute(
                    "SELECT source,code,created FROM reason WHERE state IN ('pending','delivered')"
                    f" AND seat IN ({','.join('?' * len(enabled))}) ORDER BY created LIMIT 1",
                    enabled,
                ).fetchone()
                metrics = [dict(r) for r in db.execute("SELECT * FROM metric ORDER BY source")]
                counts = dict(db.execute("SELECT state, COUNT(*) FROM reason GROUP BY state").fetchall())
                degraded = degraded_delivery(data, db, now)
        except store.Degraded:
            print(f"WATCH|mode={w.get('mode')}|generation={w.get('generation')}|heartbeat_s=none|state=degraded")
            return 2
    condition = (
        "off"
        if w.get("mode") != "shadow"
        else "fenced"
        if not live
        else "stale"
        if age is None or age > store.STALE_S
        else "live"
    )
    print(
        f"WATCH|mode={w.get('mode')}|generation={w.get('generation')}"
        f"|heartbeat_s={'none' if age is None else int(age)}|state={condition}"
    )
    for h in health:
        last = "none" if h["ok"] is None else int(now - h["ok"])
        gap = "none" if h["failing"] is None else int(now - h["failing"])
        print(f"SOURCE|{h['source']}|last_ok_s={last}|gap_s={gap}|failures={h['failures']}")
    if gaps:
        print(f"PR-GAPS|count={len(gaps)}|prs={','.join(map(str, gaps[:20]))}")
    if oldest:
        print(f"OLDEST|{oldest['source']}|{oldest['code']}|age_s={int(now - oldest['created'])}")
    print("REASONS|" + "|".join(f"{k}={counts.get(k, 0)}" for k in store.OPEN + store.CLOSED))
    for m in metrics:
        print(f"CALLS|{m['source']}|calls={m['calls']}|bytes={m['bytes']}|errors={m['errors']}")
    q = w.get("quiet") or {}
    print(f"QUIET|{'on' if q.get('on') else 'off'}|minutes={q.get('minutes', '-') if q.get('on') else '-'}")
    print(f"SUBSCRIBED|{len(w.get('subscriptions') or {})}")
    if degraded:
        print(f"DELIVERY|degraded|batches={degraded}")
    return 0


def degraded_delivery(data, db, now, stale=None) -> int:
    """Subscribed seats whose eligible work is past every supervisor's grace: neither the receiver nor a
    supervisor took it. A delivered batch counts from delivery, other work from its oldest reason."""
    _, paused, holds = engine.pause_state(data)
    n = 0
    subscriptions = (store.section(data) or {}).get("subscriptions") or {}
    if stale is None:
        stale = engine.stale_reasons(data, db, now, subscriptions)
    for sid, sub in subscriptions.items():
        seat = data["seats"].get(sid)
        run = seat and binding.active(seat)
        if not run or run["id"] != sub["execution"]:
            continue
        if not seat.get("parent"):
            continue  # Root delivery has its own overdue-root alarm.
        levels = len(engine.ancestors(data, sid))
        b = db.execute("SELECT * FROM batch WHERE seat=? AND state='open' ORDER BY id LIMIT 1", (sid,)).fetchone()
        rows = engine.eligible_pending(data, db, sid, sid in paused, holds, stale)
        active = (
            []
            if b is None
            else [
                r
                for r in engine.members(db, b["id"])
                if r["state"] == "delivered" and engine.eligible(data, r, sid in paused, holds, stale)
            ]
        )
        if active and b["delivered"] is not None:
            base = b["delivered"]
        else:
            rows += active
            if not rows:
                continue
            base = min(r["created"] for r in rows)
        if now - base >= store.GRACE_S * (levels + 1):
            n += 1
    return n


def overdue_root(data, db, now, stale=None) -> bool:
    """Eligible work for an enabled root that no verified wait took within the grace, even with a fresh
    heartbeat. A shadow reason is hypothetical: an unsubscribed seat still runs its existing waits."""
    _, paused, holds = engine.pause_state(data)
    subscriptions = (store.section(data) or {}).get("subscriptions") or {}
    if stale is None:
        stale = engine.stale_reasons(data, db, now, subscriptions)
    for sid, sub in subscriptions.items():
        seat = data["seats"].get(sid)
        run = seat and binding.active(seat)
        if not run or seat.get("parent") or run["id"] != sub["execution"]:
            continue
        if store.verified_waiter(data, db, sid, run["id"]) in ("self", "parent"):
            continue
        for r in db.execute(
            "SELECT * FROM reason WHERE seat=? AND state IN ('pending','delivered') AND created <= ?",
            (sid, now - store.GRACE_S),
        ):
            if engine.eligible(data, r, sid in paused, holds, stale):
                return True
    return False


def report(args, now=None) -> int:
    """Seatless and read-only: shadow evidence by role for comparison with the existing waits."""
    now = wall() if now is None else now
    if not 1 <= args.hours <= 168:
        raise Refused("report hours must be 1 to 168")
    if not state.managed():
        print("REPORT|samples=0|state=unmanaged")
        return 0
    with store.locked() as data, store.database(data, write=False) as db:
        lines = metrics.report(db, now, args.hours * 3600)
    print("\n".join(lines))
    return 0


def switch(args, now=None) -> int:
    """Seatless. Respect both pause sources. Alert once per outage. A failed check exits 2."""
    now = wall() if now is None else now
    with store.locked() as data:
        fleet_paused, _, _ = engine.pause_state(data)
        if fleet_paused:
            print("SWITCH|paused")
            return 0
        w = store.section(data)
        if not w or w.get("mode") != "shadow":
            print("SWITCH|off")
            return 0
        problems = []
        with store.database(data, write=False) as db:
            if not store.generation_live(data, db, w["generation"]):
                problems.append("fenced")
            age = store.heartbeat_age(data, now)
            if age is None or age > store.STALE_S:
                problems.append("heartbeat")
            stale = engine.stale_reasons(data, db, now, w.get("subscriptions") or {})
            if overdue_root(data, db, now, stale):
                problems.append("overdue-root")
            if degraded_delivery(data, db, now, stale):
                problems.append("delivery")
    marker = store.directory() / "switch.json"
    import json

    try:
        known = json.loads(marker.read_text())
    except (OSError, ValueError):
        known = {}
    if not problems:
        if known:
            marker.unlink(missing_ok=True)
        print("SWITCH|ok")
        return 0
    key = ",".join(problems)
    if known.get("key") == key:
        print(f"SWITCH|outage|{key}|since={known.get('since')}")
        return 0
    store.directory().mkdir(exist_ok=True)
    state.write_atomic(marker, json.dumps(dict(key=key, since=int(now))))
    print(f"SWITCH|alert|{key}")
    return 0


# --- seat waits and receipts ----------------------------------------------


def live_collector(data, db, now):
    """None while the collector can serve waits, else (exit code, line)."""
    w = store.section(data) or {}
    if w.get("mode") != "shadow" or not store.generation_live(data, db, w["generation"]):
        return 2, "WAIT|degraded|reason=collector"
    age = store.heartbeat_age(data, now)
    if age is None or age > store.STALE_S:
        return 2, "WAIT|degraded|reason=heartbeat"
    return None


def wait(args, clock=None, out=None) -> int:
    """A direct wait, a forward-only wait or a parent registration. They share one claim per execution, so a
    direct wait and a parent registration never cover the same execution at once."""
    clock = clock or engine.Clock()
    out = out or sys.stdout
    data = state.read()
    seat, run = binding.resolve(data, write=True)
    sid, rid = seat["id"], run["id"]
    forward_only = getattr(args, "forward", False)

    def check(data, db, now):
        s = data["seats"].get(sid)
        r = s and binding.active(s)
        if not r or r["id"] != rid:
            return 1, "WAIT|fallback|reason=execution"
        sub = store.subscription(data, sid, rid)
        if forward_only:
            if sub:
                return 1, "WAIT|fallback|reason=subscribed: use aos watch wait"
            if not engine.subscribed_children(data, sid):
                return 1, "WAIT|fallback|reason=no-subscribed-child"
        elif not sub:
            return 1, "WAIT|fallback|reason=not-enabled"
        return live_collector(data, db, now) or (0, sub)

    if args.via_parent:
        with store.locked() as data, store.database(data) as db:
            code, sub = check(data, db, clock.now())
            if code:
                print(sub, file=out)
                return code
            parent = data["seats"].get(seat.get("parent") or "")
            prun = parent and binding.active(parent)
            if not prun or not sources.live(parent):
                raise Refused("no active parent transport")
            routes = receivers.routes(data["seats"])
            if routes.get(sid) != "unique" or routes.get(parent["id"]) != "unique":
                raise Refused("no unique delivery route for the relay")
            if store.held(store.waiter_lock(rid)):
                print("WAIT|busy|transport=self", file=out)
                return 1
            db.execute(
                "INSERT INTO waiter VALUES(?,?,?,?) ON CONFLICT(seat,execution) DO UPDATE SET transport=excluded.transport,"
                " since=excluded.since",
                (sid, rid, "parent", clock.now()),
            )
            covered = store.verified_waiter(data, db, sid, rid) == "parent"
        print(
            f"WAIT|registered|transport=parent|seat={sid}|parent={parent['id']}"
            f"|parent_waiting={'yes' if covered else 'no'}",
            file=out,
        )
        return 0
    lock = store.try_lock(store.waiter_lock(rid))
    if lock is None:
        print("WAIT|busy", file=out)
        return 1
    deadline = clock.now() + args.max_m * 60
    transport = "forward" if forward_only else "self"
    try:
        while True:
            now = clock.now()
            with store.locked() as data:
                _, paused, holds = engine.pause_state(data)
                with store.database(data) as db:
                    code, sub = check(data, db, now)
                    if code:
                        print(sub, file=out)
                        return code
                    # A direct wait ends any parent registration of this execution.
                    db.execute(
                        "INSERT INTO waiter VALUES(?,?,?,?) ON CONFLICT(seat,execution) DO UPDATE SET"
                        " transport=excluded.transport, since=excluded.since",
                        (sid, rid, transport, now),
                    )
                    epoch = None if forward_only else sub["epoch"]
                    lines, b = engine.wake(data, db, now, sid, rid, epoch, paused, holds, own=not forward_only)
                    if b is not None:
                        db.execute(
                            "INSERT OR IGNORE INTO receipt VALUES(?,?,?,?,?)", (b["token"], sid, rid, "delivered", now)
                        )
            if lines:
                print("\n".join(lines), file=out, flush=True)
                return 0
            if now >= deadline:
                print(f"WAIT|idle|minutes={args.max_m:g}", file=out)
                return 0
            clock.sleep(min(engine.LOCAL_S, max(0.0, deadline - now)))
    finally:
        os.close(lock)


def fetch(args, clock=None, out=None) -> int:
    """After a forwarded pointer: print this execution's current batch. A replaced token yields its successor.
    Never sleeps, never changes the transport and never acknowledges."""
    now = clock.now() if clock else wall()
    out = out or sys.stdout
    if not store.TOKEN.fullmatch(args.token):
        raise Refused("not a delivery token")
    with store.locked() as data:
        _, paused, holds = engine.pause_state(data)
        with store.database(data) as db:
            seat, run = binding.resolve(data, write=True)
            sid, rid = seat["id"], run["id"]
            b = db.execute("SELECT * FROM batch WHERE token=?", (args.token,)).fetchone()
            if b is None or b["seat"] != sid or b["execution"] != rid:
                raise Refused("unknown token for this execution")
            sub = store.subscription(data, sid, rid)
            if not sub:
                print("WAIT|fallback|reason=not-enabled", file=out)
                return 1
            degraded = live_collector(data, db, now)
            if degraded:
                print(degraded[1], file=out)
                return degraded[0]
            stale = engine.stale_reasons(data, db, now, [sid])
            current = engine.own_batch(data, db, now, sid, rid, sub["epoch"], sid in paused, holds, stale)
            lines = engine.batch_lines(db, current) if current is not None else []
            if current is not None:
                db.execute(
                    "INSERT OR IGNORE INTO receipt VALUES(?,?,?,?,?)", (current["token"], sid, rid, "delivered", now)
                )
    if current is None or current["token"] != args.token:
        lines.insert(0, f"WATCH-STALE|token={args.token}")
    if current is None:
        lines.append("WAIT|empty")
    print("\n".join(lines), file=out)
    return 0


def ack(args, clock=None) -> int:
    now = clock.now() if clock else wall()
    with store.locked() as data, store.database(data) as db:
        seat, run = binding.resolve(data, write=True)
        result = engine.acknowledge(data, db, now, seat["id"], run["id"], args.token)
    print(f"ACK|{result}|token={args.token}")
    return 0


# --- activation gates -----------------------------------------------------


def enable(args, now=None) -> int:
    """Subscribe one exact execution. Repeating the same enable changes nothing. A subscription of an ended
    execution is replaced: its tokens fence and its pending work waits for the current one."""
    now = wall() if now is None else now
    if not operator(args):
        raise Refused("only a confirmed primary operator enables managed delivery")
    store.checked_id(args.seat)
    store.checked_id(args.execution)
    gate = "pilot" if args.pilot else "parity"
    with state.transaction() as d:
        w = store.section(d)
        if not w or not store.collector_fresh(d, now):
            raise Refused("no live shadow collector")
        seat = d["seats"].get(args.seat)
        run = seat and binding.active(seat)
        if not seat or seat.get("status") != "active" or not run or run["id"] != args.execution:
            raise Refused("stale or unbound seat")
        parent = d["seats"].get(seat.get("parent") or "")
        if parent is None and seat["skill"] != "pr-director":
            raise Refused("standalone root: keep the manual path")
        if parent is not None and not (sources.live(parent) and binding.active(parent)):
            raise Refused("no active supervisor fallback")
        if engine.handoff_open(d, seat["id"]):
            raise Refused("handoff open")
        routes = receivers.routes(d["seats"])
        for sid in (seat["id"], *((parent["id"],) if parent else ())):
            if routes.get(sid) != "unique":
                raise Refused(f"no unique delivery route for {sid}: {routes.get(sid)}")
        subs = w.setdefault("subscriptions", {})
        with store.database(d) as db:
            # Subscriptions of ended executions are stale. Fence their tokens and drop them.
            for sid, sub in list(subs.items()):
                other = d["seats"].get(sid)
                orun = other and binding.active(other)
                if not orun or orun["id"] != sub["execution"]:
                    metrics.switch(d, db, now, sid, "shadow")
                    store.fence_seat(d, db, now, sid, sub["execution"], "fenced")
                    subs.pop(sid)
            if args.pilot and any(k != seat["id"] for k in subs):
                raise Refused("pilot: one receiver at a time")
            same = subs.get(seat["id"])
            if same is not None:
                same["gate"] = gate
                print(f"ENABLED|{args.seat}|{args.execution}|gate={gate}|unchanged")
                return 0
            metrics.switch(d, db, now, seat["id"], "enabled")
            w["epochs"] = w.get("epochs", 0) + 1
            subs[seat["id"]] = dict(execution=run["id"], epoch=w["epochs"], since=int(now), gate=gate)
            engine.fence_stale(d, db, now)
    print(f"ENABLED|{args.seat}|{args.execution}|gate={gate}")
    if parent is not None and parent["id"] not in subs:
        # The unsubscribed parent forwards through a forward-only wait. It needs no subscription.
        print(f"PARENT|{parent['id']}|arm=aos watch wait --forward")
    return 0


def disable(args, now=None) -> int:
    now = wall() if now is None else now
    if not operator(args):
        raise Refused("only a confirmed primary operator disables managed delivery")
    with state.transaction() as d:
        w = store.section(d)
        sub = ((w or {}).get("subscriptions") or {}).get(args.seat)
        if not sub or sub["execution"] != args.execution:
            raise Refused("no matching subscription")
        with store.database(d) as db:
            result = engine.fence_for_handoff(d, db, now, args.seat, args.execution)
    print(f"DISABLED|{args.seat}|{args.execution}|fenced={result['fenced']}|pending={result['pending']}")
    return 0


def quiet(args, now=None) -> int:
    now = wall() if now is None else now
    if args.action == "status":
        with store.locked() as data:
            q = (store.section(data) or {}).get("quiet") or {}
        print(f"QUIET|{'on' if q.get('on') else 'off'}|minutes={q.get('minutes', '-') if q.get('on') else '-'}")
        return 0
    if args.action == "on" and not (args.minutes and 5 <= args.minutes <= 1440):
        raise Refused("quiet minutes must be 5 to 1440")
    with state.transaction() as d:
        w = store.section(d)
        if not w:
            raise Refused("watch not initialized")
        if not operator(args):
            seat, run = binding.resolve(d, write=True)
            sup = w.get("supervisor") or {}
            if seat["skill"] != "pr-director" and (seat["id"], run["id"]) != (sup.get("seat"), sup.get("execution")):
                raise Refused("operator or supervisor authority required")
        w["quiet"] = dict(on=True, minutes=args.minutes, since=int(now)) if args.action == "on" else None
    return quiet(argparse.Namespace(action="status"))


# --- the command line -----------------------------------------------------


def parse(argv):
    p = argparse.ArgumentParser(prog="aos watch", allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", allow_abbrev=False)
    s.add_argument("--shadow", action="store_true")
    s.add_argument("--max-steps", type=int, default=None, help=argparse.SUPPRESS)
    sub.add_parser("status", allow_abbrev=False)
    sub.add_parser("switch", allow_abbrev=False)
    s = sub.add_parser("report", allow_abbrev=False)
    s.add_argument("--hours", type=float, default=24.0)
    s = sub.add_parser("wait", allow_abbrev=False)
    g = s.add_mutually_exclusive_group()
    g.add_argument("--via-parent", action="store_true")
    g.add_argument("--forward", action="store_true")
    s.add_argument("--max-m", type=float, default=60.0)
    for name in ("ack", "fetch"):
        s = sub.add_parser(name, allow_abbrev=False)
        s.add_argument("token")
    s = sub.add_parser("stop", allow_abbrev=False)
    s.add_argument("--operator", action="store_true")
    for name in ("enable", "disable"):
        s = sub.add_parser(name, allow_abbrev=False)
        s.add_argument("--seat", required=True)
        s.add_argument("--execution", required=True)
        s.add_argument("--operator", action="store_true")
        if name == "enable":
            g = s.add_mutually_exclusive_group(required=True)
            g.add_argument("--pilot", action="store_true")
            g.add_argument("--parity", action="store_true")
    s = sub.add_parser("quiet", allow_abbrev=False)
    s.add_argument("action", choices=["on", "off", "status"])
    s.add_argument("--minutes", type=int)
    s.add_argument("--operator", action="store_true")
    return p.parse_args(argv)


COMMANDS = dict(
    start=start,
    stop=stop,
    status=status,
    switch=switch,
    report=report,
    wait=wait,
    fetch=fetch,
    ack=ack,
    enable=enable,
    disable=disable,
    quiet=quiet,
)


def main(argv=None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    try:
        return COMMANDS[args.cmd](args)
    except Refused as exc:
        print(f"REFUSED|{exc}")
        return 1
    except store.Degraded as exc:
        print(f"INSTRUMENT|{exc}: restore the existing wait")
        return 2
    except (OSError, ValueError, KeyError, TypeError, TimeoutError) as exc:
        print(f"INSTRUMENT|{type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

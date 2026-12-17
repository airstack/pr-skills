"""Escalate the oldest eligible delivery per scope. No scans of historical activity."""

from aos.core.delivery import held_subject, paused
from aos.core.identity import ancestors, retired
from aos.core.watcher.config import settings
from aos.core.watcher.timing import eligible_ms

GRACE_MS = 120_000
CAP_MS = 86_400_000
CLOCK = "supervision/clock/"
ALERT = "supervision/alert/"


def manual(ctx, row):
    return bool(ctx.get("watch-mode/execution/" + row["execution"]))


def target(ctx, scope):
    """Return the receiver and active parent chain in delivery order."""
    kind, _, name = scope.partition("/")
    lane = name if kind == "lane" else None
    sid = (ctx.get(scope) or {}).get("seat") if lane else name
    if not sid or not ctx.get("seat/" + sid):
        # A lane can be between coordinators while directives continue to arrive.
        chain = [ctx.get("seat/" + root) for root in ctx.get("fleet/roots") or ()]
        chain = [r for r in chain if r and r["role"] in ("director", "queue")]
        receiver = None
    else:
        receiver, *chain = ancestors(ctx, sid)
        lane = lane or receiver.get("lane")
    held = (
        (lane and (paused(ctx, "lane/" + lane) or ctx.get("freeze-lane/" + lane)))
        or (
            receiver
            and (
                (not receiver["active"] and not receiver.get("lost"))
                or paused(ctx, "seat/" + sid)
                or manual(ctx, receiver)
                or ctx.get("freeze/" + sid)
            )
        )
        or any(ctx.get("freeze/" + r["seat"]) for r in chain)
    )
    eligible = [
        r["seat"]
        for r in chain
        if r["active"]
        and not manual(ctx, r)
        and not paused(ctx, "seat/" + r["seat"])
        and not (r.get("lane") and paused(ctx, "lane/" + r["lane"]))
    ]
    return bool(held), eligible


def alerts(ctx, scope, clock, now):
    """One alert per supervisor. An unacknowledged reminder keeps its old token."""
    chain = clock["chain"]
    for i in range(len(chain)):
        due = clock["start"] + (i + 1) * GRACE_MS
        if due > now:
            break
        if i < len(clock["levels"]):
            continue
        clock["levels"].append({"due": due})
        key = f"{ALERT}{scope}/{chain[i]}"
        ctx.put(key, {"scope": scope, "since_ms": clock["start"]})
        ctx.notify("seat/" + chain[i], "supervision.overdue", key)


def clear(ctx, scope, clock):
    for seat in clock["chain"][: len(clock["levels"])]:
        ctx.delete(f"{ALERT}{scope}/{seat}")


def evaluate(ctx, *, write):
    """The switch reads the same obligations even if no worker has run."""
    grouped = {}
    cfg = None
    if getattr(ctx, "watch_root", None):
        try:
            cfg = settings(ctx.watch_root)
        except (ValueError, OSError):
            pass  # A broken configuration must not suppress the independent switch.

    for row in ctx.deliveries():
        scope = row["scope"]
        if row["subject"].startswith("supervision/") or not scope.startswith(
            ("lane/", "seat/")
        ):
            continue
        if scope.startswith("seat/") and retired(ctx, scope[5:]):
            continue
        if cfg and row["reason"] == "inbox.unread" and 0 < row["at_ms"] <= ctx.now_ms:
            receipt = ctx.get(row["subject"])
            row = {
                **row,
                "due": eligible_ms(
                    row["reason"], row["at_ms"], receipt, cfg.normal, cfg.low
                ),
            }
        grouped.setdefault(scope, []).append(row)
    clocks = {k[len(CLOCK) :]: v for k, v in ctx.scan(CLOCK).items()}
    if write:
        for scope in clocks.keys() - grouped.keys():
            clear(ctx, scope, clocks[scope])
            ctx.delete(CLOCK + scope)
    now = ctx.now_ms
    disabled = bool(ctx.get("watch-mode/fleet"))
    fleet_hold = paused(ctx, "fleet")
    overdue = []
    root_due = held = pending = 0
    for scope, rows in grouped.items():
        blocked, chain = target(ctx, scope)
        ready = (
            []
            if disabled or fleet_hold or blocked
            else [r for r in rows if not held_subject(ctx, r["subject"], r["reason"])]
        )
        pending += len(ready)
        held += len(rows) - len(ready)
        row = min(ready or rows, key=lambda r: (r.get("due", r["at_ms"]), r["id"]))
        old = clocks.get(scope)
        if old and (
            old["token"] != row["id"]
            or old["chain"] != chain
            or old["held"] != (not ready)
        ):
            if write:
                clear(ctx, scope, old)
            # A resumed receiver gets an entire new grace interval.
            reset = old["held"] or old["chain"] != chain
            old = None
        else:
            reset = False
        if old:
            clock = {**old, "levels": [l.copy() for l in old["levels"]]}
        else:
            stamp = row["at_ms"]
            start = now if reset or not 0 < stamp <= now else stamp
            start = max(start, row.get("due", 0))
            clock = {
                "start": start,
                "token": row["id"],
                "held": not ready,
                "chain": chain,
                "levels": [],
            }
        age = max(0, now - clock["start"])
        if ready and age >= GRACE_MS:
            at_root = age >= (len(chain) + 1) * GRACE_MS
            root_due += int(at_root)
            overdue.append(
                {
                    "scope": scope,
                    "reason": row["reason"],
                    "age_s": age // 1000,
                    "operator_due": at_root,
                }
            )
            if write:
                alerts(ctx, scope, clock, now)
        if write and clock != old:
            # A healthy delivery already has its timestamp. Keep additional state
            # only for pauses, legacy untimed hints or a supervisor backoff.
            if not ready or reset or clock["levels"] or clock["start"] != row["at_ms"]:
                ctx.put(CLOCK + scope, clock)
            elif scope in clocks:
                ctx.delete(CLOCK + scope)
    overdue.sort(key=lambda x: (not x["operator_due"], -x["age_s"], x["scope"]))
    return {
        "pending": pending,
        "held": held,
        "overdue": len(overdue),
        "operator_due": root_due,
        "oldest": overdue[:16],
        "paused": fleet_hold,
        "manual": disabled,
        "generation": (ctx.get("service/watcher") or {}).get("generation"),
        "roots": len(ctx.get("fleet/roots") or ()),
    }

"""Durable progress clocks, separate from acknowledgement and delivery timers."""

from typing import Annotated

import msgspec

from aos.core.api import Name, Operation, Wire
from aos.core.identity import active_seats

from .defer import exclude
from .facts import FACT
from .timers import CAP_MS, target
from .work import runnable

POLICY = "supervision/quiet-policy"
TIMERS = "supervision/runtime/"
QUIET = "supervision/quiet"
Minutes = Annotated[int, msgspec.Meta(ge=5, le=1440)]


class Policy(Wire):
    minutes: Minutes | None


class Stall(Wire):
    seat: Name
    age_s: int
    supervisor: Name | None
    operator_due: bool


class Progress(Wire):
    deferred: int
    runnable: int
    stalled: int
    operator_stalls: int
    stalls: list[Stall]
    quiet_minutes: Minutes | None
    quiet_due: bool


def configure(ctx, p):
    if p.minutes != ctx.get(POLICY):
        if p.minutes is None:
            ctx.delete(POLICY)
        else:
            ctx.put(POLICY, p.minutes)
    return {"minutes": p.minutes}


configure_op = Operation(
    "supervision.quiet",
    Policy,
    configure,
    ("operator", "director", "queue"),
    "supervision.quiet.changed",
    Policy,
    replay="resource",
)


def forget(ctx, key, alarm):
    if ctx.get(key):
        ctx.delete(key)
    if ctx.get(alarm):
        ctx.delete(alarm)


def notify(ctx, key, recipient, reason):
    if ctx.get(key) != recipient or not ctx.pending(key):
        ctx.put(key, recipient)
        ctx.notify("seat/" + recipient, "supervision." + reason, key)


def runtime(ctx, write):
    seats = {row["seat"]: row for row in active_seats(ctx, require_active_chain=True)}
    active = runnable(ctx, seats)
    deferred = exclude(ctx, seats, active, write)
    minutes = ctx.get(POLICY)
    interval = (minutes or 30) * 60000
    now = ctx.now_ms
    settings = ctx.revision(POLICY)
    facts = {sid: ctx.revision(FACT + "seat/" + sid) for sid in seats}
    timers = ctx.scan(TIMERS)
    if write:
        for key in timers:
            sid = key[len(TIMERS) :]
            if sid not in active:
                forget(ctx, key, "supervision/stall/" + sid)
    root = next(
        (s for s, r in seats.items() if r["role"] in ("director", "queue")), None
    )
    if root and target(ctx, "seat/" + root)[0]:
        root = None
    stalls = []
    root_alert = False
    for sid, chain in sorted(active.items()):
        key = TIMERS + sid
        alarm = "supervision/stall/" + sid
        stamp = [
            seats[sid]["execution"],
            facts[sid],
            settings,
            chain,
        ]
        old = timers.get(key)
        if not old or old["stamp"] != stamp:
            if write:
                if ctx.get(alarm):
                    ctx.delete(alarm)
                ctx.put(
                    key,
                    {
                        "stamp": stamp,
                        "start": now,
                        "next": now + interval,
                        "delay": interval,
                    },
                )
            continue
        age = max(0, now - old["start"])
        if age < interval:
            continue
        step = age // interval
        operator = step > len(chain)
        recipient = chain[min(step, len(chain)) - 1] if chain else None
        stalls.append(
            {
                "seat": sid,
                "age_s": age // 1000,
                "supervisor": recipient,
                "operator_due": operator,
            }
        )
        if root and recipient == root:
            root_alert = True
        if write and recipient and now >= old["next"]:
            notify(ctx, alarm, recipient, "stall")
            delay = interval if step < len(chain) else min(CAP_MS, old["delay"] * 2)
            ctx.put(key, {**old, "next": now + delay, "delay": delay})
    stalls.sort(key=lambda row: (not row["operator_due"], -row["age_s"], row["seat"]))
    quiet_due = quiet(
        ctx,
        active,
        minutes,
        root,
        root_alert,
        max(facts.values(), default=0),
        settings,
        write,
    )
    return {
        "deferred": deferred,
        "runnable": len(active),
        "stalled": len(stalls),
        "stalls": stalls[:16],
        "operator_stalls": sum(row["operator_due"] for row in stalls),
        "quiet_minutes": minutes,
        "quiet_due": quiet_due,
    }


def quiet(ctx, active, minutes, root, coalesced, revision, settings, write):
    alarm = "supervision/quiet-alert"
    if not active or not minutes or not root:
        if write:
            forget(ctx, QUIET, alarm)
        return False
    now = ctx.now_ms
    timer = ctx.get(QUIET)
    if (
        not timer
        or timer["root"] != root
        or timer["settings"] != settings
        or timer["revision"] < revision
    ):
        if write:
            if ctx.get(alarm):
                ctx.delete(alarm)
            delay = minutes * 60000
            ctx.put(
                QUIET,
                {
                    "revision": revision,
                    "settings": settings,
                    "root": root,
                    "delay": delay,
                    "next": now + delay,
                    "alerted": False,
                },
            )
        return False
    due = now >= timer["next"]
    if write:
        if coalesced and ctx.get(alarm):
            ctx.delete(alarm)
        if due:
            if not coalesced:
                notify(ctx, alarm, root, "quiet")
            delay = min(CAP_MS, timer["delay"] * 2)
            ctx.put(
                QUIET, {**timer, "next": now + delay, "delay": delay, "alerted": True}
            )
    return due or timer["alerted"]

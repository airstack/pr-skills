"""Private messages. A wake acknowledgment never consumes an instruction."""

from time import time_ns
from typing import Annotated, Literal

import msgspec

from aos.core.api import Context, Name, Operation, Refused, Wire
from aos.core.delivery import paused
from aos.core.identity import active_seats, actor_for, ancestors, retired, selectors
from aos.core.registry import digest
from aos.core.state import State

from .paging import ListMail, Page, Priority, mailbox

Selector = Annotated[
    str,
    msgspec.Meta(
        max_length=70,
        pattern=r"^(?:(?:seat|lane)/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}|(?:pr|issue)/[1-9][0-9]{0,18}|[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63})(?![\s\S])",
    ),
]
Body = Annotated[str, msgspec.Meta(min_length=1, max_length=16384)]
roles = (
    "director",
    "queue",
    "work-on-issue",
    "owner",
    "coordinator",
    "implementer",
    "reviewer",
    "merger",
    "designer",
    "ruler",
)


class _LegacySend(Wire):
    target: Selector
    subject: Name
    message: Name
    body: Body | None = None
    key: Name | None = None
    replace: Name | None = None
    notify_ack: bool = False


class Send(_LegacySend):
    priority: Priority = "normal"


class MessageRef(Wire):
    message: Name


class Ack(Wire):
    messages: Annotated[list[Name], msgspec.Meta(min_length=1, max_length=32)]


class Acknowledged(Wire):
    messages: list[Name]


class Header(Wire):
    message: Name
    subject: Name
    state: Literal["pending", "read", "acked", "cleared", "cancelled", "superseded"]


class Content(Header):
    ack_command: str | None
    body: Body | None
    sender: Name
    target: Selector
    key: Name | None


class Status(Wire):
    message: Name
    state: str
    counts: dict[str, int]


def superior(ctx, seat):
    return ctx.actor.role == "director" or any(
        r["seat"] == ctx.actor.seat for r in ancestors(ctx, seat)
    )


def authorized(ctx, target, persistent):
    if ctx.actor.role == "director":
        return
    if target.startswith("seat/"):
        name = target[5:]
        if not ctx.get("seat/" + name):
            raise Refused("inbox.inactive_recipient")
        if superior(ctx, name):
            return
        if not persistent and any(
            r["seat"] == name for r in ancestors(ctx, ctx.actor.seat)
        ):
            return
    elif target.startswith("lane/"):
        row = ctx.get("seat/" + ctx.actor.seat)
        if row["role"] == "coordinator" and row["lane"] == target[5:]:
            return
    elif target.startswith(("pr/", "issue/")):
        owner = (ctx.get("reservation/" + target) or {}).get("owner")
        if owner and superior(ctx, owner):
            return
    raise Refused("inbox.outside_assignment")


def authorize_sender(ctx, row):
    if row["sender"] != ctx.actor.seat and not superior(ctx, row["sender"]):
        raise Refused("inbox.not_sender")
    if row["sender"] != ctx.actor.seat:
        authorized(ctx, row["target"], bool(row["key"]))


def receipt_path(seat, message):
    return f"inbox-to/{seat}/{message}"


def deliver(ctx, row, seat):
    key = receipt_path(seat, row["message"])
    ctx.put(
        key,
        {
            "state": "pending",
            "execution": seat_execution(ctx, seat),
            "priority": row.get("priority", "normal"),
        },
    )
    ctx.notify("seat/" + seat, "inbox.unread", key)


def seat_execution(ctx, seat):
    return ctx.get("seat/" + seat)["execution"]


def slot(target, key):
    return f"inbox-slot/{target}/{key}"


def refresh(ctx, seat):
    """Re-evaluate one recipient after binding, continuation or scope changes."""
    current = ctx.get("seat/" + seat)
    scopes = selectors(ctx, seat) if current and current["active"] else set()
    for path, entry in ctx.scan("inbox-to/" + seat + "/").items():
        message = path.rsplit("/", 1)[1]
        row = ctx.get("inbox/" + message)
        if not scopes or (row["key"] and row["target"] not in scopes):
            if current and current.get("lost"):
                continue
            if row["key"] and row["state"] == "current" and seat in row["audience"]:
                row["audience"].remove(seat)
                ctx.put("inbox/" + message, row)
            ctx.delete(path)
        elif (
            entry["execution"] != current["execution"]
            and entry["state"] in ("read", "pending")
            and not row["key"]
        ):
            deliver(ctx, row, seat)
    for target in sorted(scopes):
        for ref in ctx.scan(f"inbox-slot/{target}/").values():
            name = ref["message"]
            entry = ctx.get(receipt_path(seat, name))
            if entry and entry["execution"] == current["execution"]:
                continue
            row = ctx.get("inbox/" + name)
            if seat not in row["audience"]:
                row["audience"].append(seat)
                ctx.put("inbox/" + name, row)
            deliver(ctx, row, seat)


def current_message(ctx, message):
    row = ctx.get("inbox/" + message)
    if not row or row["state"] != "current":
        raise Refused("inbox.stale_message")
    return row


def remove(ctx, row, state):
    name = row["message"]
    if row["key"]:
        path = slot(row["target"], row["key"])
        if ctx.get(path) != {"message": name}:
            raise Refused("inbox.stale_message")
        ctx.delete(path)
    ctx.put("inbox/" + name, {**row, "state": state, "body": None})
    for seat in row["audience"]:
        path = receipt_path(seat, name)
        entry = ctx.get(path)
        if not entry:
            continue
        if entry["state"] in ("read", "acked"):
            ctx.put(path, {**entry, "state": state})
            ctx.notify("seat/" + seat, "inbox." + state, path)
        else:
            ctx.delete(path)
    return {"message": name}


def send(ctx, p):
    target = p.target if "/" in p.target or p.target == "fleet" else "seat/" + p.target
    authorized(ctx, target, bool(p.key))
    if p.body is not None and (
        not p.body.strip() or "\x00" in p.body or len(p.body.encode()) > 16384
    ):
        raise Refused("inbox.empty_body")
    if p.key and (
        p.key in ("pause", "hold") or p.key.startswith(("hold.", "control."))
    ):
        raise Refused("inbox.reserved_key")
    prior = ctx.get("inbox/" + p.message)
    intent = digest([ctx.actor.seat, p])
    if prior:
        if "priority" not in prior and p.priority == "normal":
            # Keep the original Struct field order when comparing pre-RC8 mail.
            legacy = _LegacySend(
                *(getattr(p, k) for k in _LegacySend.__struct_fields__)
            )
            intent = digest([ctx.actor.seat, legacy])
        if prior["intent"] == intent and prior["state"] == "current":
            return {"message": p.message}
        raise Refused("inbox.message_exists")
    if target.startswith("seat/"):
        candidate = ctx.get(target)
        if not candidate or not candidate["active"]:
            raise Refused("inbox.inactive_recipient")
        recipients = [candidate["seat"]]
    else:
        recipients = [
            r["seat"] for r in active_seats(ctx) if target in selectors(ctx, r["seat"])
        ]
    if not recipients and not p.key:
        raise Refused("inbox.empty_audience")
    if p.key:
        path = slot(target, p.key)
        current = ctx.get(path)
        if (current and current["message"]) != p.replace:
            raise Refused("inbox.slot_conflict")
        if current:
            prior = current_message(ctx, p.replace)
            authorize_sender(ctx, prior)
            remove(ctx, prior, "superseded")
        ctx.put(path, {"message": p.message})
    elif p.replace:
        raise Refused("inbox.key_required")
    # The writer checks the counter revision alongside the receipts and wakes.
    sequence = (ctx.get("inbox-clock/sequence") or 0) + 1
    ctx.put("inbox-clock/sequence", sequence)
    row = {
        **msgspec.to_builtins(p),
        "sequence": sequence,
        "at_ms": ctx.now_ms,
        "intent": intent,
        "target": target,
        "sender": ctx.actor.seat,
        "execution": ctx.actor.execution,
        "audience": recipients,
        "state": "current",
    }
    ctx.put("inbox/" + p.message, row)
    for seat in recipients:
        deliver(ctx, row, seat)
    return {"message": p.message}


def read(ctx, p):
    path = receipt_path(ctx.actor.seat, p.message)
    entry = ctx.get(path)
    if not entry:
        raise Refused("inbox.wrong_recipient")
    row = ctx.get("inbox/" + p.message)
    if entry["state"] in ("cancelled", "cleared", "superseded"):
        ctx.delete(path)
    if entry["state"] == "pending":
        entry = {**entry, "state": "read", "execution": ctx.actor.execution}
        ctx.put(path, entry)
    return {
        "message": p.message,
        "state": entry["state"],
        "ack_command": f"aos inbox ack {p.message}"
        if entry["state"] == "read"
        else None,
        **{k: row[k] for k in ("body", "subject", "sender", "target", "key")},
    }


def ack(ctx, p):
    if len(set(p.messages)) != len(p.messages):
        raise Refused("inbox.duplicate_ack")
    for name in p.messages:
        path = receipt_path(ctx.actor.seat, name)
        entry = ctx.get(path)
        row = current_message(ctx, name)
        if (
            not entry
            or entry["state"] not in ("read", "acked")
            or (
                entry["execution"] != ctx.actor.execution
                and (entry["state"] != "acked" or row["key"])
            )
        ):
            raise Refused("inbox.read_required")
        if entry["state"] == "acked":
            continue
        ctx.put(path, {**entry, "state": "acked"})
        if row["notify_ack"] and not retired(ctx, row["sender"]):
            ctx.notify("seat/" + row["sender"], "inbox.acknowledged", path)
    return {"messages": p.messages}


def watch_page(db, caller):
    """Preview mail inside the watcher's authenticated receiver snapshot."""
    state = State.reader(db)
    ctx = Context(None, time_ns() // 1_000_000, state.read, state.scan)
    ctx.fleet, ctx.epoch = state.fleet, state.epoch
    ctx.actor = actor_for(ctx, caller)
    if ctx.actor.role not in roles:
        raise Refused("role_denied")
    seat = ctx.get("seat/" + caller.seat)
    scopes = ["fleet", "seat/" + caller.seat]
    if seat.get("lane"):
        scopes.append("lane/" + seat["lane"])
    if any(paused(ctx, scope) for scope in scopes):
        return {}
    return mailbox(ctx, ListMail(pending_only=True))


def status(ctx, p):
    row = ctx.get("inbox/" + p.message)
    if not row:
        raise Refused("inbox.unknown")
    authorize_sender(ctx, row)
    counts = {}
    for seat in row["audience"]:
        state = (ctx.get(receipt_path(seat, p.message)) or {}).get("state", "ended")
        counts[state] = counts.get(state, 0) + 1
    return {"message": p.message, "state": row["state"], "counts": counts}


def change(ctx, p, kind):
    row = current_message(ctx, p.message)
    authorize_sender(ctx, row)
    if bool(row["key"]) != (kind == "cleared"):
        raise Refused("inbox.wrong_kind")
    return remove(ctx, row, kind)


operations = (
    Operation(
        "inbox.send",
        Send,
        send,
        roles,
        "inbox.message.created",
        MessageRef,
        replay="resource",
    ),
    Operation(
        "inbox.read",
        MessageRef,
        read,
        roles,
        "inbox.message.read",
        Content,
        replay="resource",
    ),
    Operation(
        "inbox.ack",
        Ack,
        ack,
        roles,
        "inbox.message.acknowledged",
        Acknowledged,
        replay="resource",
    ),
    Operation(
        "inbox.list",
        ListMail,
        mailbox,
        roles,
        "inbox.message.listed",
        Page,
        kind="read",
    ),
    Operation(
        "inbox.status",
        MessageRef,
        status,
        roles,
        "inbox.message.inspected",
        Status,
        kind="read",
    ),
    Operation(
        "inbox.clear",
        MessageRef,
        lambda ctx, p: change(ctx, p, "cleared"),
        roles,
        "inbox.message.cleared",
        MessageRef,
    ),
    Operation(
        "inbox.cancel",
        MessageRef,
        lambda ctx, p: change(ctx, p, "cancelled"),
        roles,
        "inbox.message.cancelled",
        MessageRef,
    ),
)

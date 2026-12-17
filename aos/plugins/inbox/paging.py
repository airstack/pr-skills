"""Receiver-scoped keyset pagination shared by watch and inbox list."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from typing import Annotated, Literal

import msgspec

from aos.core.api import Name, Refused, Wire, encode
from aos.core.registry import digest

Priority = Literal["urgent", "normal", "low"]
PAGE_BYTES = 8192
# Two copies of the cursor plus the longest invocation, counters and end marker.
NAVIGATION_BYTES = 1536


class ListMail(Wire):
    after: str | None = None
    limit: Annotated[int, msgspec.Meta(ge=1, le=50)] = 20
    include_acked: bool = False
    pending_only: bool = False
    priority: Priority | None = None
    order: Literal["priority", "chronological"] = "priority"


class Preview(Wire):
    message: Name
    subject: Name
    state: str
    priority: Priority
    sequence: int
    at_ms: int
    read_command: str


class Page(Wire):
    total: int
    urgent: int
    omitted: int
    items: list[Preview]
    after: str | None
    next_command: str | None
    end: str


class Cursor(Wire):
    boundary: int
    now_ms: int
    last: tuple[int, int, str] | None
    urgent_through: int
    resume_original: bool


def token(binding, cursor):
    data = urlsafe_b64encode(encode(cursor)).decode()
    return data + "." + digest([binding, cursor])


def resume(ctx, p, binding, restart):
    if p.after is None:
        boundary = ctx.get("inbox-clock/sequence") or 0
        return Cursor(boundary, ctx.now_ms, None, boundary, False)
    # This checksum detects a mismatched view. Access always comes from the
    # authenticated receiver's live receipts, never from any cursor field.
    if len(p.after) <= 512:
        try:
            cursor = msgspec.json.decode(
                urlsafe_b64decode(p.after.partition(".")[0]), type=Cursor
            )
            if token(binding, cursor) == p.after:
                return cursor
        except (ValueError, msgspec.DecodeError):
            pass
    error = Refused("inbox.invalid_cursor")
    error.next_command = restart
    raise error


def rank(item, cursor, order):
    if order == "chronological" or item["priority"] == "urgent":
        return 0
    if item["priority"] == "low":
        return 1 if cursor.now_ms - item["at_ms"] >= 300_000 else 3
    return 2


def mailbox(ctx, p):
    actor = ctx.actor
    prefix = "aos inbox"
    restart = f"{prefix} list --limit {p.limit} --order {p.order}"
    if p.priority:
        restart += " --priority " + p.priority
    if p.include_acked:
        restart += " --include-acked"
    if p.pending_only:
        restart += " --pending-only"
    binding = [ctx.fleet, ctx.epoch, actor.seat, actor.execution, restart]
    cursor = resume(ctx, p, binding, restart)
    original, arrivals = [], []
    for path, entry in ctx.scan("inbox-to/" + actor.seat + "/").items():
        if p.pending_only and (
            entry["state"] != "pending" or entry["execution"] != actor.execution
        ):
            continue
        if not p.include_acked and entry["state"] == "acked":
            continue
        name = path.rsplit("/", 1)[1]
        row = ctx.get("inbox/" + name)
        priority = row.get("priority", "normal")
        if p.priority and priority != p.priority:
            continue
        sequence = row.get("sequence", 0)
        item = {
            "message": name,
            "subject": row["subject"],
            "state": entry["state"],
            "priority": priority,
            "sequence": sequence,
            "at_ms": row.get("at_ms", 0),
            "read_command": f"{prefix} read {name}",
        }
        # Legacy imports share sequence zero. Avoid embedding private IDs in cursors.
        key = (rank(item, cursor, p.order), sequence, digest(name))
        if sequence <= cursor.boundary:
            if cursor.last is None or key > cursor.last:
                original.append((key, item))
        elif priority == "urgent" and sequence > cursor.urgent_through:
            arrivals.append((key, item))

    original.sort(key=lambda pair: pair[0])
    arrivals.sort(key=lambda pair: pair[0])
    total = len(original) + len(arrivals)
    urgent = len(arrivals) + sum(item["priority"] == "urgent" for _, item in original)
    last, through = cursor.last, cursor.urgent_through
    items = []
    budget = PAGE_BYTES - NAVIGATION_BYTES
    # Reserve one original slot under continuous arrivals. A one-item page
    # alternates between the overlay and the snapshot when both have work.
    cap = p.limit
    if original:
        cap = (0 if cursor.resume_original else 1) if p.limit == 1 else p.limit - 1
    for key, item in arrivals[:cap]:
        size = len(encode(item)) + 1
        if budget < size + (len(encode(original[0][1])) + 1 if original else 0):
            break
        budget -= size
        items.append(item)
        through = key[1]
    for key, item in original:
        size = len(encode(item)) + 1
        if len(items) >= p.limit or budget < size:
            break
        budget -= size
        items.append(item)
        last = key

    omitted = total - len(items)
    after = None
    if omitted:
        after = token(
            binding,
            Cursor(cursor.boundary, cursor.now_ms, last, through, last == cursor.last),
        )
    return {
        "total": total,
        "urgent": urgent,
        "omitted": omitted,
        "items": items,
        "after": after,
        "next_command": f"{restart} --after {after}" if after else None,
        "end": "END INBOX",
    }

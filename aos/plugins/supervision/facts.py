"""Project verified work transitions into current seat revision markers."""

FACT = "supervision/fact/"


def address(order):
    return (
        "seat/" + order["recipient"]
        if order.get("recipient")
        else "lane/" + order["lane"]
    )


def project(ctx, op, params, result):
    """Run before commit. A marker's revision records a change, never a timestamp."""
    if op.name.startswith("supervision."):
        return
    changed = set()
    for key in tuple(ctx.changes):
        if not key.startswith(
            (
                "scheduler/pr/",
                "review/",
                "effect/",
                "decision/",
                "board/",
                "assignment/",
                "seat/",
            )
        ):
            continue
        row = ctx.get(key)
        old = ctx.before(key) or {}
        if not isinstance(row, dict) or not isinstance(old, dict) or old == row:
            continue
        if (
            key.startswith("scheduler/pr/")
            and old.get("head")
            and row.get("head")
            and row.get("pr")
            and old["head"] != row["head"]
        ):
            owner = (ctx.get(f"reservation/pr/{row['pr']}") or {}).get("owner")
            if owner:
                changed.add(owner)
                for child in ctx.get("children/" + owner) or ():
                    seat = ctx.get("seat/" + child)
                    if (
                        seat
                        and seat.get("role") == "implementer"
                        and seat.get("pr") in (None, row["pr"])
                    ):
                        changed.add(child)
        elif (
            key.startswith("review/")
            and "/result/" in key
            and key.count("/") == 3
            and row.get("verdict")
        ):
            _, pr, _, sid = key.split("/")
            changed.update((sid, (ctx.get("review/" + pr) or {}).get("owner")))
        elif key.startswith("decision/") and row.get("status") != old.get("status"):
            changed.update(row.get(k) for k in ("owner", "requester", "ruler"))
        elif (
            key.startswith("effect/")
            and row.get("phase") == "done"
            and old.get("phase") == "pending"
        ):
            if row.get("kind") in {
                "launch",
                "cancel",
                "commit",
                "push",
                "update",
                "draft",
                "ready",
                "merge",
            }:
                changed.add(row.get("seat"))
        elif (
            key.startswith("assignment/")
            and row.get("phase") == "released"
            and old.get("phase") != "released"
        ):
            changed.update((row.get("owner"), row.get("supervisor")))
        elif (
            key.startswith("board/")
            and (row.get("recipient") or row.get("lane"))
            and "read" in row
            and (not old or old.get("read") != row["read"])
        ):
            scope = address(row)
            index = FACT + "orders/" + scope
            count = (
                (ctx.get(index) or 0)
                + int(not row["read"])
                - int(bool(old) and old.get("read") is False)
            )
            if count > 0:
                ctx.put(index, count)
            elif ctx.get(index):
                ctx.delete(index)
            if old and row["read"]:
                changed.add(ctx.actor.seat)
        elif key.startswith("seat/") and not row.get("active") and ctx.get(FACT + key):
            ctx.delete(FACT + key)
    for sid in sorted(changed - {None}):
        if (ctx.get("seat/" + sid) or {}).get("active"):
            ctx.put(FACT + "seat/" + sid, True)

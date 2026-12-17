"""Only the assigned ruler may reply. Only the requester may unblock a ruling."""

import msgspec

from aos.core.api import Refused
from aos.core.identity import check_frozen
from aos.core.registry import digest
from aos.plugins.scheduler import guard

CLOSED = ("closed", "superseded")


def pending(ctx, owner, pr):
    """A ruling stays open across replies, abstentions and timeouts."""
    indexes = ctx.get("decisions/open/" + owner) or {}
    for did, kind in indexes.items():
        if kind != "ruling":
            continue
        row = ctx.get("decision/" + did)
        if not row:
            raise Refused("decision.missing_record")
        if (
            row["owner"] == owner
            and row["status"] not in CLOSED
            and row["pr"] in (None, pr)
        ):
            return True
    return False


def parties(row):
    return {row["requester"], row["owner"], row["ruler"]}


def freeze(ctx, row):
    for seat in sorted(parties(row)):
        check_frozen(ctx, seat)
    for kind in ("issue", "pr"):
        number = row[kind]
        if number and ctx.get(f"freeze-{kind}/{number}"):
            raise Refused("handoff.frozen_subject")


def current(ctx, row):
    freeze(ctx, row)
    work = guard(ctx, row["owner"], pr=row["pr"], issue=row["issue"], write=False)
    if not work:
        raise Refused("decision.assignment_required")
    supervisors = {row["owner"], work["root"], work["supervisor"]}
    if row["requester"] not in supervisors:
        raise Refused("decision.outside_assignment")
    target = ctx.get("seat/" + row["ruler"])
    if (
        not target
        or not target["active"]
        or target["role"] != "ruler"
        or target["parent"] not in supervisors
    ):
        raise Refused("decision.wrong_receiver")
    if (
        target["execution"] != row["execution"]
        or target["pr"] != row["pr"]
        or target["issue"] != row["issue"]
    ):
        raise Refused("decision.stale_receiver")
    if row["pr"]:
        pr = row["pr"]
        evidence = ctx.get(f"scheduler/pr/{pr}") or {}
        if evidence.get("head") != row["head"] or evidence.get("state") != "open":
            raise Refused("decision.stale_head")


def view(ctx, row):
    return {
        **row,
        "expired": row["status"] == "pending" and row["deadline_ms"] <= ctx.now_ms,
    }


def store(ctx, row):
    key = "decision/" + row["id"]
    ctx.put(key, row)
    timer = "decisions/timer/" + row["id"]
    if row["status"] == "pending":
        ctx.put(timer, {"id": row["id"], "deadline_ms": row["deadline_ms"]})
    elif ctx.get(timer):
        ctx.delete(timer)
    for seat in sorted(parties(row)):
        index = "decisions/open/" + seat
        entries = ctx.get(index) or {}
        if row["status"] in CLOSED:
            entries.pop(row["id"], None)
        elif row["id"] in entries:
            continue
        else:
            if len(entries) >= 256:
                raise Refused("decision.too_many_open")
            entries[row["id"]] = row["kind"]
        if entries:
            ctx.put(index, entries)
        else:
            ctx.delete(index)
    if row["status"] not in CLOSED:
        target = row["ruler"] if row["status"] == "pending" else row["requester"]
        ctx.notify("seat/" + target, "decision." + row["status"], key)
    return view(ctx, row)


def ask(ctx, p):
    if (p.pr is None) == (p.issue is None) or (p.head is None) != (p.pr is None):
        raise Refused("decision.invalid_scope")
    recipient = ctx.get("seat/" + p.ruler) or {}
    row = {
        **msgspec.to_builtins(p),
        "requester": ctx.actor.seat,
        "execution": recipient.get("execution"),
    }
    current(ctx, row)
    question = digest([p.owner, p.question])
    index = "decisions/latest/" + question
    latest = ctx.get(index)
    if latest:
        old = ctx.get("decision/" + latest)
        freeze(ctx, old)
        if p.revision < old["revision"]:
            raise Refused("decision.obsolete_revision")
        if p.revision == old["revision"]:
            if old["status"] in CLOSED or any(old[k] != v for k, v in row.items()):
                raise Refused("decision.conflicting_revision")
            return view(ctx, old)
        if old["status"] not in CLOSED:
            if old["status"] == "escalated" or old["requester"] != ctx.actor.seat:
                raise Refused("decision.reconcile_first")
            store(ctx, {**old, "status": "superseded"})
    did = digest([question, p.revision])
    ctx.put(index, did)
    return store(
        ctx,
        {
            **row,
            "id": did,
            "status": "pending",
            "response": None,
            "resolution": None,
            "deadline_ms": ctx.now_ms + p.seconds * 1000,
        },
    )


def lookup(ctx, p):
    row = ctx.get("decision/" + p.id)
    if not row or ctx.actor.seat not in parties(row):
        raise Refused("decision.inaccessible")
    return row


def status(ctx, p):
    return view(ctx, lookup(ctx, p))


def answer(ctx, p):
    row = lookup(ctx, p)
    current(ctx, row)
    if ctx.actor.seat != row["ruler"] or ctx.actor.execution != row["execution"]:
        raise Refused("decision.wrong_receiver")
    if p.kind != row["kind"] or p.revision != row["revision"]:
        raise Refused("decision.wrong_authority")
    state = "abstained" if p.abstain else "answered"
    if row["status"] == state and row["response"] == p.ref:
        return view(ctx, row)
    if row["status"] != "pending" or ctx.now_ms >= row["deadline_ms"]:
        raise Refused("decision.obsolete_or_expired")
    ctx.valid_until_ms = min(
        ctx.valid_until_ms or row["deadline_ms"], row["deadline_ms"]
    )
    return store(ctx, {**row, "status": state, "response": p.ref})


def resolve(ctx, p, state):
    row = lookup(ctx, p)
    # Even if the head moved or a ruler disappeared, the requester can
    # explicitly close stale work after every relevant freeze is lifted.
    freeze(ctx, row)
    if row["requester"] != ctx.actor.seat:
        raise Refused("decision.wrong_requester")
    if row["status"] == state and row["resolution"] == p.ref:
        return view(ctx, row)
    if row["status"] in CLOSED or row["status"] == state:
        raise Refused("decision.already_resolved")
    return store(ctx, {**row, "status": state, "resolution": p.ref})


def close(ctx, p):
    return resolve(ctx, p, "closed")


def escalate(ctx, p):
    return resolve(ctx, p, "escalated")


def expire(ctx, p):
    """The watcher can report a missed deadline. Only the requester can close it."""
    count = 0
    for key, timer in ctx.scan("decisions/timer/").items():
        if timer["deadline_ms"] > ctx.now_ms:
            continue
        row = ctx.get("decision/" + timer["id"])
        if row and row["status"] == "pending":
            try:
                freeze(ctx, row)
            except Refused as exc:
                if not str(exc).startswith("handoff.frozen"):
                    raise
                continue
            ctx.notify(
                "seat/" + row["requester"], "decision.expired", "decision/" + row["id"]
            )
            count += 1
        ctx.delete(key)
        if count == 32:
            break
    return {"expired": count}

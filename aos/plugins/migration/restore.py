"""Validate a detached snapshot and stage its mappings in one private workspace."""

from time import monotonic
from uuid import uuid4

import msgspec

from aos.core.api import Actor, Context, Name, encode
from aos.core.identity import OPERATOR
from aos.core.registry import digest
from aos.plugins import controls, inbox, seats
from aos.plugins.scheduler import assignments
from aos.plugins.scheduler.contracts import Assignment
from aos.sdk import connect

from .landing import rechecks
from .snapshot import require


def receiver(run):
    sub = run.get("subagent") or ""
    if run.get("thread"):
        address = ("thread", run["thread"], sub)
    else:
        require(run.get("session") and run.get("harness"), "receiver_missing")
        address = ("session", run["harness"], run["session"], sub)
    actor = run.get("thread") or run.get("codexThread") or run["session"]
    return "route-" + digest(address), "actor-" + digest([actor, sub])


def restore_seats(ctx, data):
    active = {}
    executions = {}
    for sid, row in data["seats"].items():
        require(
            row["id"] == sid
            and row["fleet"] == data["fleet"]
            and row["status"] in ("active", "completed"),
            "invalid_seat",
        )
        msgspec.convert(sid, Name)
        for run in row["executions"]:
            eid = msgspec.convert(run["id"], Name)
            require(eid not in executions, "duplicate_execution")
            executions[eid] = sid
            if row["skill"] == "pr-implementer":
                _, identity = receiver(run)
                owner = msgspec.convert(row["parent"], Name)
                prs = set(row.get("prs", []))
                if row["scope"].get("pr"):
                    prs.add(row["scope"]["pr"])
                require(
                    all(type(pr) is int and pr > 0 for pr in prs),
                    "invalid_author_scope",
                )
                for pr in prs or [None]:
                    seats.record_author(ctx, owner, pr, identity)
            if not run.get("ended"):
                require(
                    row["status"] == "active" and run is row["executions"][-1],
                    "execution_mismatch",
                )
        if row["status"] == "active":
            require(
                row["executions"] and not row["executions"][-1].get("ended"),
                "receiver_missing",
            )
            active[sid] = row
    roots = {sid for sid, row in active.items() if row["parent"] is None}
    require(roots == data.get("roots", {}).keys(), "root_mismatch")
    bound = {}
    while len(bound) < len(active):
        ready = [
            sid
            for sid, row in active.items()
            if sid not in bound and (not row["parent"] or row["parent"] in bound)
        ]
        require(ready, "broken_supervision")
        for sid in ready:
            row = active[sid]
            run = row["executions"][-1]
            require(
                run["machine"] == data["machine"]
                and run["repository"] == data["repository"]
                and run["alias"] == data["primary"],
                "receiver_identity",
            )
            route, identity = receiver(run)
            parent = row["parent"]
            role = row["skill"].removeprefix("pr-")
            if parent is None:
                if role == "coordinator":
                    role = "queue"
                expected = {
                    "director": "director",
                    "queue": "queue",
                    "work-on-issue": "item",
                }.get(role)
                require(
                    expected and data["roots"][sid]["kind"] == expected, "root_role"
                )
            scope = row["scope"]
            if role == "work-on-issue":
                require(
                    not (row.get("prs") or len(row.get("issues", [])) > 1),
                    "standalone_scope_requires_observation",
                )
            request = msgspec.convert(
                {
                    "seat": sid,
                    "execution": run["id"],
                    "identity": identity,
                    "role": role,
                    "lane": row.get("lane"),
                    "parent": parent,
                    "route": route,
                    "pr": scope.get("pr"),
                    "issue": scope.get("issue"),
                },
                seats.Bind,
            )
            ctx.actor = (
                bound[parent]
                if parent
                else Actor(OPERATOR.seat, OPERATOR.execution, "operator")
            )
            seats.bind(ctx, request)
            bound[sid] = Actor(sid, run["id"], role)
    return bound, executions


def restore_assignments(ctx, data, bound):
    owners = {sid for sid, actor in bound.items() if actor.role == "owner"}
    require(owners == data.get("assignments", {}).keys(), "assignment_owners")
    for sid, record in data.get("assignments", {}).items():
        seat = ctx.get("seat/" + sid)
        parent = ctx.get("seat/" + seat["parent"])
        root = parent["parent"] or seat["parent"]
        require(record["root"] == root and root in data["roots"], "assignment_root")
        require(
            (record["prs"] or record["issues"])
            and all(
                len(set(record[kind])) == len(record[kind])
                and set(data["seats"][sid].get(kind, [])) == set(record[kind])
                for kind in ("issues", "prs")
            ),
            "assignment_scope",
        )
        request = "legacy-" + digest(sid)
        work = msgspec.convert(
            {
                "request": request,
                "owner": sid,
                "supervisor": seat["parent"],
                "root": root,
                "phase": "dispatched",
                "lane": seat["lane"],
                "terminal": record["terminal"],
                "issues": record["issues"],
                "prs": record["prs"],
            },
            Assignment,
        )
        ctx.actor = bound[seat["parent"]]
        assignments.save(ctx, msgspec.to_builtins(work))
        ctx.put("scheduler/request/" + seat["parent"] + "/" + request, sid)


def selector(row):
    kind, value = row["scope"], row["target"]
    if kind == "fleet":
        require(value == "*", "fleet_scope")
        return "fleet", {}
    require(kind in ("seat", "lane", "pr", "issue"), "mail_scope")
    target = msgspec.convert(kind + "/" + value, inbox.Selector)
    return target, {kind: int(value) if kind in ("pr", "issue") else value}


def restore_control(ctx, token, selector_fields, slot, body):
    action = "all" if slot == "pause" else slot.removeprefix("hold.")
    require(
        slot in ("pause", "hold.push", "hold.commit", "hold.ready", "hold.merge"),
        "unknown_control",
    )
    request = msgspec.convert(
        {"token": token, "action": action, **selector_fields}, controls.Control
    )
    controls.hold(ctx, request)
    key = controls.target(request)
    ctx.put(key, {**ctx.get(key), "reason": body})


def restore_mail(ctx, snapshot, bound, executions):
    paused = False
    ctx.actor = Actor("operator", "local", "operator")
    for raw in snapshot.mail:
        op = raw["op"]
        require(executions.get(raw["execution"]) == raw["sender"], "mail_sender")
        target, fields = selector(raw)
        uid = "m-" + str(raw["id"])
        if op == "control":
            restore_control(ctx, uid, fields, raw["slot"], raw["body"])
            paused |= target == "fleet" and raw["slot"] == "pause"
            continue
        require(
            op in ("keyed", "event", "cancelled", "released", "cleared", "resumed"),
            "mail_operation",
        )
        keyed = op == "keyed"
        if keyed:
            audience = [sid for sid in bound if target in inbox.selectors(ctx, sid)]
        else:
            require(
                all(
                    sid in snapshot.fleet["seats"] and pending in (0, 1)
                    for sid, pending in raw["audience"].items()
                ),
                "mail_audience",
            )
            audience = [sid for sid in raw["audience"] if sid in bound]
            if not audience:
                continue
        msg = msgspec.convert(
            {
                "target": target,
                "message": uid,
                "subject": "imported-" + op,
                "key": raw["slot"] if keyed else None,
                "body": raw["body"] or None,
                "notify_ack": bool(raw["notify"]),
            },
            inbox.Send,
        )
        if keyed:
            path = inbox.slot(target, msg.key)
            require(not ctx.get(path), "duplicate_mail_slot")
            ctx.put(path, {"message": uid})
        if op in ("event", "keyed"):
            require(
                msg.body and msg.body.strip() and "\x00" not in msg.body,
                "empty_message",
            )
        row = {
            **msgspec.to_builtins(msg),
            "sender": raw["sender"],
            "execution": raw["execution"],
            "audience": audience,
            "state": "current",
            "intent": digest([uid, snapshot.digest]),
        }
        ctx.put("inbox/" + uid, row)
        for sid in audience:
            execution = bound[sid].execution
            seen = raw["receipts"].get((sid, execution))
            acknowledged = bool(seen) if keyed else not raw["audience"][sid]
            if not keyed:
                require(
                    acknowledged
                    == any(
                        confirmed
                        for (member, _), confirmed in raw["receipts"].items()
                        if member == sid
                    ),
                    "receipt_mismatch",
                )
            state = (
                "acked" if acknowledged else "read" if seen is not None else "pending"
            )
            path = inbox.receipt_path(sid, uid)
            ctx.put(path, {"state": state, "execution": execution})
            if not acknowledged:
                ctx.notify("seat/" + sid, "inbox.unread", path)
    if snapshot.legacy_pause and not paused:
        restore_control(ctx, "legacy-pause", {}, "pause", "Imported director pause")


def restore(snapshot, directory):
    # These are typed, private domain planners. The caller can never set a
    # resource key or pass a replacement dictionary through the CLI.
    with connect(directory) as sdk:
        return populate(sdk, snapshot)


def populate(sdk, snapshot, *, rebind=None):
    state = sdk.state
    ctx = Context(None, 0, state.read, state.scan)
    bound, executions = restore_seats(ctx, snapshot.fleet)
    restore_assignments(ctx, snapshot.fleet, bound)
    restore_mail(ctx, snapshot, bound, executions)
    rechecks(ctx, snapshot)
    if rebind:
        rebind(ctx, bound)
    ctx.put(
        "migration/source",
        {
            "digest": snapshot.digest,
            "schema": 1,
            "activation": "paused" if rebind else "blocked",
            "epoch": snapshot.fleet["epoch"],
        },
    )
    signals = [
        (
            uuid4(),
            subject,
            scope,
            encode(
                {
                    "type": "work.pending",
                    "reason": reason,
                    "subject": subject,
                    "root": uuid4(),
                    "key": digest([snapshot.digest, subject]),
                }
            ),
        )
        for scope, reason, subject in sorted(ctx.wakes)
    ]
    state.commit(ctx, None, b"{}", signals, monotonic() + 30)
    require(
        state.db.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
        "invalid_destination",
    )
    require(sum(sdk.store.counts().values()) == len(signals), "missing_delivery")
    return len(signals)

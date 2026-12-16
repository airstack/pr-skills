#!/usr/bin/env python3
"""Single-seat handoff: freeze one subtree, fence its execution and bind one successor on the same seat.

Phases: frozen, disabled, bound, reconciled, complete. Every change runs under the board and fleet locks and
compares the expected phase and identities. A retry of the same transition with the same evidence is a no-op.
Gate helpers stay import-light: aos_mail_store, board_core and the assignment checks call them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

import aos_state as state
from aos_state import Refused

OPEN = ("frozen", "disabled", "bound", "reconciled")
LIVE_LEASE = ("launching", "active", "stopping")
MODEL = re.compile(r"[a-zA-Z0-9._:/+-]+")
NEXT = dict(
    frozen="inventory, reconcile writes, revalidate the pick and placement, verify shutdown, then disable",
    disabled="launch the successor with the claim, then bind",
    bound="the successor reconciles and attests; if it failed, disable it with fresh proof",
    reconciled="the supervisor or operator completes",
)


# --- gates -----------------------------------------------------------------


def subtree(seats, sid):
    found, todo = {sid}, [sid]
    while todo:
        parent = todo.pop()
        for s in seats.values():
            if s.get("parent") == parent and s["id"] not in found:
                found.add(s["id"])
                todo.append(s["id"])
    return found


def records(data):
    return [r for r in data.get("handoffs", {}).values() if r["phase"] in OPEN]


def covering(data, sid):
    """The open handoff whose subtree contains `sid`, else None."""
    for r in records(data):
        if sid in subtree(data["seats"], r["seat"]):
            return r
    return None


def overlapping(data, sid):
    """An open handoff that covers `sid` or any of its descendants."""
    tree = subtree(data["seats"], sid)
    for r in records(data):
        if r["seat"] in tree or sid in subtree(data["seats"], r["seat"]):
            return r
    return None


def work(data, r):
    """PRs, issues and lanes that belong to a frozen subtree, including its root reservation."""
    prs, issues, lanes = set(), set(), set()
    tree = subtree(data["seats"], r["seat"])
    rows = [data.get("roots", {}).get(r["seat"])] + [data.get("assignments", {}).get(s) for s in tree]
    for sid in tree:
        seat = data["seats"][sid]
        rows.append(dict(prs=seat.get("prs", []), issues=seat.get("issues", [])))
        for key, bucket in (("pr", prs), ("issue", issues)):
            if n := seat.get("scope", {}).get(key):
                bucket.add(n)
    for row in filter(None, rows):
        prs.update(row.get("prs", []))
        issues.update(row.get("issues", []))
    seat = data["seats"][r["seat"]]
    if seat["skill"] == "pr-coordinator" and seat.get("lane"):
        lanes.add(seat["lane"])
    return prs, issues, lanes


def refusal(r):
    return f"handoff|{r['seat']}|{r['phase']}: wait for completion"


def check(data, seat=None, *, pr=None, issues=(), lane=None):
    """Refuse a dispatch or write by a frozen seat, or on work that a frozen subtree owns."""
    if not data.get("handoffs"):
        return
    if seat and seat.get("id") in data["seats"] and (r := covering(data, seat["id"])):
        raise Refused(refusal(r))
    for r in records(data):
        prs, owned, lanes = work(data, r)
        if (pr is not None and pr in prs) or owned.intersection(issues or ()) or (lane and lane in lanes):
            raise Refused(refusal(r))


def frozen(data, owner):
    """True for a legacy frozen assignment or an owner inside an open handoff."""
    return bool(data.get("assignments", {}).get(owner, {}).get("frozen")) or covering(data, owner) is not None


def check_idle(data, sid):
    """Ordinary continue, retire, end, abandon, recover and release refuse while a handoff is open."""
    if data.get("handoffs") and (r := overlapping(data, sid)):
        raise Refused(refusal(r))


def fenced(data, sid, execution):
    """True when `execution` of `sid` was fenced by a handoff. A watcher rejects delivery tokens bound to it."""
    return any(f"{sid}={execution}" in r.get("fenced", []) for r in data.get("handoffs", {}).values())


# --- authority -------------------------------------------------------------


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def operator():
    here = Path.cwd()
    import aos_env

    if aos_env.primary_root(here) != aos_env.checkout_root(here):
        raise Refused("run operator handoff steps in the primary checkout")
    if os.environ.get("AOS_AGENT") or os.environ.get("AOS_EXECUTION"):
        raise Refused("operator steps run without a seat binding: unset AOS_AGENT and AOS_EXECUTION")
    return dict(kind="operator")


def authority(data, sid, as_operator):
    """The current logical supervisor advances its child's handoff. Only the operator acts for a root."""
    import aos_binding

    if as_operator:
        return operator()
    seat = data["seats"][sid]
    if not seat.get("parent"):
        raise Refused("root handoff needs the primary operator (--operator)")
    actor, run = aos_binding.resolve(data, write=True)
    if actor["id"] != seat["parent"]:
        raise Refused("only the logical supervisor or the primary operator")
    if r := covering(data, actor["id"]):
        raise Refused("supervisor frozen by " + refusal(r) + ": use the primary operator")
    return dict(kind="supervisor", seat=actor["id"], execution=run["id"])


def record(data, sid, *phases):
    r = data.get("handoffs", {}).get(sid)
    if not r or r["phase"] not in phases:
        raise Refused(f"expected handoff phase {'|'.join(phases)} for {sid}, found {r['phase'] if r else 'none'}")
    return r


def advance(r, phase, by, evidence):
    r["steps"][phase] = dict(at=state.now(), by=by, evidence=digest(evidence))
    r.update(phase=phase, revision=r["revision"] + 1, updated=state.now())


def same(r, phase, evidence):
    """An identical retry of a transition that already applied."""
    step = r["steps"].get(phase)
    if r["phase"] != phase or not step:
        return False
    if step["evidence"] != digest(evidence):
        raise Refused(f"handoff already {phase} with different evidence")
    return True


# --- obligations -----------------------------------------------------------


def subjects(data, sid):
    """The control scopes that apply to one seat, including its reserved assignment or root work."""
    import aos_mail_store as mail

    found = set(mail.membership(data["seats"][sid]))
    for row in (data.get("assignments", {}).get(sid), data.get("roots", {}).get(sid)):
        for kind in ("pr", "issue"):
            found.update((kind, str(n)) for n in (row or {}).get(kind + "s", []))
    return found


def mailbox(data, tree):
    """Per seat: each applicable message ID with its op, slot and receipt state. Never bodies or routes."""
    import aos_binding
    import aos_mail_store as mail

    rows = []
    with mail.database(data) as db:
        if db is None:
            return rows
        marks = ",".join("?" * len(tree))
        seats = sorted(tree)
        live = {r["id"]: r for r in db.execute("SELECT id,scope,target,slot,op FROM live")}
        persistent = [r for r in live.values() if r["op"] in ("control", "keyed")]
        waiting = {
            (r["seat"], r["id"])
            for r in db.execute(f"SELECT id,seat FROM audience WHERE pending=1 AND seat IN ({marks})", seats)
        }
        acks = {}
        for r in db.execute(
            f"SELECT id,seat,execution FROM receipt WHERE ack IS NOT NULL AND seat IN ({marks})"
            " AND id IN (SELECT id FROM current)",
            seats,
        ):
            acks.setdefault((r["seat"], r["id"]), set()).add(r["execution"])
        for sid in seats:
            pairs_ = subjects(data, sid)
            run = (aos_binding.active(data["seats"][sid]) or {}).get("id")
            ids = {m for s, m in waiting if s == sid} | {
                r["id"] for r in persistent if (r["scope"], r["target"]) in pairs_
            }
            for mid in sorted(ids):
                row = live.get(mid)
                if row is None:
                    continue
                done = acks.get((sid, mid), set())
                acked = run in done if row["op"] in ("control", "keyed") else bool(done)
                rows.append([sid, mid, row["op"], row["slot"], "acknowledged" if acked else "open"])
    return rows


def effects(data, sid):
    """Pending effects of the subtree, and pending effects by any other seat on the subtree's PRs."""
    tree = subtree(data["seats"], sid)
    prs, _, _ = work(data, dict(seat=sid))
    return sorted(
        k
        for k, e in data.get("effects", {}).items()
        if e["state"] == "pending" and (e["seat"] in tree or e.get("pr") in prs)
    )


def touches(data, sid, external=True):
    """True when the landing lease is held in the subtree, or covers one of its PRs unless `external` is False."""
    lease = data.get("landing", {}).get("lease") or {}
    if {lease.get("root"), lease.get("merger")} & subtree(data["seats"], sid):
        return True
    prs = work(data, dict(seat=sid))[0] if external else set()
    return bool({lease.get("pr"), *(lease.get("prs") or []), *(row[0] for row in lease.get("batch") or [])} & prs)


def obligations(data, sid):
    """Everything the successor must have reconciled, as one comparable snapshot of exact IDs and revisions."""
    import aos_binding

    seats = data["seats"]
    tree = subtree(seats, sid)
    landing = data.get("landing", {})
    lease = landing.get("lease") or {}
    prs, _, _ = work(data, dict(seat=sid))
    reviews, rulings = data.get("reviews", {}), data.get("classifications", {})
    view = dict(
        children=sorted([s, seats[s]["status"], (aos_binding.active(seats[s]) or {}).get("id")] for s in tree - {sid}),
        effects=effects(data, sid),
        decisions=sorted(
            [k, d["status"], digest(d)]
            for k, d in data.get("decisions", {}).items()
            if {d.get("owner"), d.get("requester"), d.get("recipient")} & tree
            and d["status"] not in ("closed", "superseded")
        ),
        queue=sorted(
            [q["pr"], q["head"], q["owner"], digest(q)] for q in landing.get("queue", []) if q["owner"] in tree
        ),
        lease=[lease.get("phase"), lease.get("generation"), digest(lease)] if touches(data, sid) else [],
        assignments=sorted(
            [s, a["prs"], a["issues"], a["terminal"], digest(a)]
            for s, a in data.get("assignments", {}).items()
            if s in tree
        ),
        root=data.get("roots", {}).get(sid),
        reviews=sorted(
            [n, digest(reviews.get(str(n))), digest(rulings.get(str(n)))]
            for n in prs
            if str(n) in reviews or str(n) in rulings
        ),
        inbox=mailbox(data, tree),
    )
    return view


def check_route(data, sid, successor):
    """The successor stays the active execution, and its delivery address stays unique among live receivers."""
    import aos_binding
    from aos_receivers import routes

    if (aos_binding.active(data["seats"][sid]) or {}).get("id") != successor:
        raise Refused("successor no longer active: alert the operator")
    if routes(data["seats"]).get(sid) != "unique":
        raise Refused("successor route missing or shared: verify delivery before continuing")


def live_lease(data, sid, external=True):
    lease = data.get("landing", {}).get("lease") or {}
    if lease.get("phase") in LIVE_LEASE and touches(data, sid, external):
        return lease
    return None


def settled(data, sid):
    """The successor attests only after every write on the frozen work is settled, by whoever is authorized."""
    if lease := live_lease(data, sid):
        raise Refused(f"live merger {lease.get('merger') or '-'}: its root stops or confirms the landing lease")
    tree = subtree(data["seats"], sid)
    if pending := effects(data, sid):
        external = [k for k in pending if data["effects"][k]["seat"] not in tree]
        if external:
            raise Refused("pending effects on frozen work: their issuer reconciles: " + ",".join(external[:10]))
        raise Refused("reconcile pending effects first: " + ",".join(pending[:10]))


# --- watch -----------------------------------------------------------------


class Broken(Exception):
    """A broken read of watch storage. Exit 2. The transaction rolls back and the freeze stays."""


def fence_watch(data, r):
    """Fence every execution this handoff fenced in the watch store: open tokens, waits and subscriptions.

    Pending reasons stay for the successor. Idempotent, so a retry after a crash finishes the work.
    Without a watch section there is nothing to fence and nothing is created. The caller holds the board
    and fleet locks; the watch database commits before fleet state saves.
    """
    import aos_watch_store as store

    if store.section(data) is None:
        return
    import aos_watch_engine as engine

    try:
        with store.database(data) as db:
            now = time.time()
            for entry in r.get("fenced", []):
                sid, _, execution = entry.partition("=")
                engine.fence_for_handoff(data, db, now, sid, execution)
    except store.Degraded as exc:
        raise Broken(f"watch store: {exc}: restore it before this step") from exc


def watch_view(data, tree):
    """Per seat: the watch subscription, open batches, registered waits and pending reasons. Counts only."""
    import aos_watch_store as store

    if store.section(data) is None:
        return ["WATCH|off"]
    import aos_watch_engine as engine

    rows = []
    try:
        with store.database(data, write=False) as db:
            for sid in sorted(tree):
                found = engine.inventory(db, sid)
                sub = store.subscription(data, sid)
                if sub or found["batches"] or found["waits"] or found["pending"]:
                    rows.append(
                        f"WATCH|{sid}|subscribed={sub['execution'] if sub else '-'}|batches={len(found['batches'])}"
                        f"|waits={len(found['waits'])}|pending={found['pending']}"
                    )
    except store.Degraded as exc:
        raise Broken(f"watch store: {exc}: restore it before this step") from exc
    return rows or ["WATCH|idle"]


# --- transitions -----------------------------------------------------------


def begin(data, a):
    import aos_binding

    seat = data["seats"].get(a.seat)
    run = seat and aos_binding.active(seat)
    if not run or seat["status"] != "active" or run["id"] != a.execution:
        raise Refused("stale seat or execution: reread aos seats show")
    who = authority(data, a.seat, a.operator)
    evidence = dict(execution=a.execution, reason=a.reason, who=who)
    current = data.get("handoffs", {}).get(a.seat)
    if current and current["phase"] in OPEN:
        if same(current, "frozen", evidence) and current["execution"] == a.execution:
            return current
        raise Refused(refusal(current))
    if r := overlapping(data, a.seat):
        raise Refused("overlapping " + refusal(r))
    r = dict(
        seat=a.seat,
        execution=a.execution,
        parent=seat.get("parent"),
        skill=seat["skill"],
        reason=a.reason,
        phase="frozen",
        revision=0,
        started=state.now(),
        steps={},
        fenced=list((current or {}).get("fenced", [])),
    )
    data.setdefault("handoffs", {})[a.seat] = r
    advance(r, "frozen", who, evidence)
    return r


def pairs(values, flag):
    out = {}
    for value in values:
        sid, sep, execution = value.partition("=")
        if not sep or not sid or not execution or sid in out:
            raise Refused(f"use {flag} SEAT=EXECUTION once per child")
        out[sid] = execution
    return out


def disable(data, a):
    import aos_binding

    r = record(data, a.seat, "frozen", "disabled", "bound", "reconciled")
    who = authority(data, a.seat, a.operator)
    survivors, lost = pairs(a.survivor, "--survivor"), pairs(a.lost, "--lost")
    proof = (a.evidence or "").strip()
    if not proof or len(proof) > 500 or "\n" in proof:
        raise Refused("give one line of shutdown proof or operator confirmation with --evidence")
    seats = data["seats"]
    seat = seats[a.seat]
    target = r.get("target") or dict(
        model=a.model if a.model is not None else seat["scope"].get("model"),
        effort=a.effort if a.effort is not None else seat["scope"].get("effort"),
    )
    for value in (a.model, a.effort):
        if value is not None and not MODEL.fullmatch(value):
            raise Refused("invalid model or effort")
    evidence = dict(execution=a.execution, proof=proof, survivors=survivors, lost=lost, model=a.model, effort=a.effort)
    if same(r, "disabled", evidence):
        fence_watch(data, r)
        return r
    if r["phase"] in ("bound", "reconciled"):
        return replace(data, r, a, who, proof, evidence)
    if a.execution != r["execution"]:
        raise Refused("stale execution")
    run = aos_binding.active(seat)
    if not run or run["id"] != a.execution:
        raise Refused("stale execution: the expected receiver is no longer active")
    tree = subtree(seats, a.seat)
    if lease := live_lease(data, a.seat, external=False):
        raise Refused(f"live merger {lease.get('merger') or '-'}: close or reconcile the landing lease first")
    if set(survivors) & set(lost):
        raise Refused("a child is either a survivor or lost")
    for sid, execution in {**survivors, **lost}.items():
        child = seats.get(sid)
        if sid not in tree - {a.seat} or not child or (aos_binding.active(child) or {}).get("id") != execution:
            raise Refused(f"stale child {sid}: reread aos handoff inventory")
    missing = sorted(
        s for s in tree - {a.seat} if aos_binding.active(seats[s]) and s not in survivors and s not in lost
    )
    if missing:
        raise Refused("classify each active child as --survivor or --lost: " + ",".join(missing))
    for sid in lost:
        child = seats[sid]
        aos_binding.active(child).update(ended=state.now(), reason="handoff-lost")
        child["status"] = "assigned"
    run.update(ended=state.now(), reason="handoff")
    seat["status"] = "assigned"
    r["fenced"] = [*r["fenced"], f"{a.seat}={a.execution}", *(f"{s}={e}" for s, e in lost.items())]
    r.update(survivors=survivors, lost=sorted(lost), claim=secrets.token_hex(16), target=target)
    r["proofs"] = [*r.get("proofs", []), digest(proof)]
    fence_watch(data, r)
    advance(r, "disabled", who, evidence)
    return r


def replace(data, r, a, who, proof, evidence):
    """Fence a failed successor after bind and go back to disabled. The freeze, children and target stay.

    The failed execution joins the fenced list. Its claim, bind and attestation lapse. A new claim replaces them.
    """
    import aos_binding

    if a.execution != r.get("successor"):
        raise Refused("stale execution: name the bound successor")
    if a.survivor or a.lost or a.model is not None or a.effort is not None:
        raise Refused("replacing a failed successor keeps the children and the authorized model and effort")
    if digest(proof) in r.get("proofs", []):
        raise Refused("give fresh shutdown proof for the failed successor")
    seat = data["seats"][a.seat]
    run = aos_binding.active(seat)
    if run and run["id"] != a.execution:
        raise Refused("stale execution: the expected receiver is no longer active")
    if lease := live_lease(data, a.seat, external=False):
        raise Refused(f"live merger {lease.get('merger') or '-'}: close or reconcile the landing lease first")
    if run:
        run.update(ended=state.now(), reason="handoff-failed")
    seat["status"] = "assigned"
    history = {k: r["steps"][k] for k in ("disabled", "bound", "reconciled") if k in r["steps"]}
    for k in ("bound", "reconciled"):
        r["steps"].pop(k, None)
    r.setdefault("origin", r["execution"])
    r.setdefault("failed", []).append(dict(execution=a.execution, at=state.now(), steps=history))
    r["fenced"] = [*r["fenced"], f"{a.seat}={a.execution}"]
    r["execution"] = r.pop("successor")
    r.pop("attestation", None)
    r.update(claim=secrets.token_hex(16), proofs=[*r.get("proofs", []), digest(proof)])
    fence_watch(data, r)
    advance(r, "disabled", who, evidence)
    return r


def bind(data, a, rt, location):
    import aos_binding
    import aos_runtime

    r = record(data, a.seat, "disabled", "bound")
    if a.execution != r["execution"] or not secrets.compare_digest(a.claim, r.get("claim") or ""):
        raise Refused("wrong handoff claim or execution")
    from aos_receivers import address, route_key

    seat = data["seats"][a.seat]
    target = r.get("target") or {}
    for name in ("model", "effort"):
        if getattr(a, name) is not None and getattr(a, name) != target.get(name):
            raise Refused(f"{name} not authorized: the supervisor sets it at disable")
    evidence = dict(runtime=rt, model=target.get("model"), effort=target.get("effort"))
    if same(r, "bound", evidence):
        if (aos_binding.active(seat) or {}).get("id") != r["successor"]:
            raise Refused("successor no longer active: alert the operator")
        return r, aos_binding.active(seat)
    key = route_key(rt)
    if not key:
        raise Refused("missing successor route: verify delivery before binding")
    for other in data["seats"].values():
        if address(other) == key:
            raise Refused("route already bound to " + other["id"])
    aos_binding.check_receiver(rt)
    if seat["skill"] == "pr-director" and not aos_runtime.t3_on():
        raise Refused("director needs T3")
    if seat["status"] != "assigned" or aos_binding.active(seat) or seat.get("parent") != r["parent"]:
        raise Refused("seat changed during handoff: alert the operator")
    if r["parent"]:
        parent = data["seats"].get(r["parent"])
        if not parent or not aos_binding.active(parent):
            raise Refused("supervisor has no active execution: bind after the supervisor is restored")
    seat["scope"].update({k: v for k, v in target.items() if v is not None})
    run = aos_binding.start(data, seat, rt, location)
    lease = data.get("landing", {}).get("lease") or {}
    if lease.get("root") == a.seat and lease.get("phase") == "offered":
        data["landing"].pop("lease", None)
    r["successor"] = run["id"]
    advance(r, "bound", dict(kind="successor", execution=run["id"]), evidence)
    return r, run


def attest(data, a):
    import aos_binding

    r = record(data, a.seat, "bound", "reconciled")
    actor, run = aos_binding.resolve(data, write=True)
    if actor["id"] != a.seat or run["id"] != r["successor"]:
        raise Refused("only the bound successor can attest")
    seats = data["seats"]
    tree = subtree(seats, a.seat)
    settled(data, a.seat)
    for sid in tree - {a.seat}:
        child = aos_binding.active(seats[sid])
        if child and r.get("survivors", {}).get(sid) != child["id"]:
            raise Refused(f"unverified child execution {sid}: alert the operator")
    check_route(data, a.seat, r["successor"])
    view = obligations(data, a.seat)
    if r["phase"] == "reconciled" and digest(view) == r["attestation"]:
        return r  # an unchanged retry
    r["attestation"] = digest(view)
    advance(r, "reconciled", dict(kind="successor", execution=run["id"]), view)
    return r


def complete(data, a):
    import aos_binding

    r = record(data, a.seat, "reconciled", "complete")
    who = authority(data, a.seat, a.operator)
    if a.successor != r.get("successor"):
        raise Refused("wrong successor execution")
    if r["phase"] == "complete":
        return r
    check_route(data, a.seat, r["successor"])
    # Writes by other seats on the frozen work and a lease on it count too. The digest catches later changes.
    if digest(obligations(data, a.seat)) != r["attestation"]:
        raise Refused("obligations changed since attestation: the successor attests again")
    for sid in subtree(data["seats"], a.seat) - {a.seat}:
        child = aos_binding.active(data["seats"][sid])
        if child and r.get("survivors", {}).get(sid) != child["id"]:
            raise Refused(f"unverified child execution {sid}")
    advance(r, "complete", who, dict(successor=a.successor, attestation=r["attestation"]))
    r.pop("claim", None)
    return r


def abort(data, a):
    r = record(data, a.seat, "frozen")
    who = authority(data, a.seat, a.operator)
    if a.execution != r["execution"]:
        raise Refused("stale execution")
    advance(r, "aborted", who, dict(execution=a.execution))
    return r


# --- output ----------------------------------------------------------------


def line(r):
    return (
        f"HANDOFF|{r['seat']}|{r['phase']}|execution={r['execution']}|successor={r.get('successor') or '-'}"
        f"|revision={r['revision']}"
    )


def status(data, sid):
    rows = [data["handoffs"][sid]] if sid in data.get("handoffs", {}) else []
    if not sid:
        rows = records(data)
    if not rows:
        print("HANDOFF|none")
    for r in rows[:20]:
        print(line(r) + (f"|next={NEXT[r['phase']]}" if r["phase"] in NEXT else ""))


def inventory(data, a):
    """Local evidence for one handoff. Never prints routes or claims."""
    import aos_binding
    from aos_receivers import routes

    r = record(data, a.seat, *OPEN)
    if a.operator:
        operator()
    else:
        actor, run = aos_binding.resolve(data, write=True)
        if actor["id"] not in (r["parent"], a.seat) or (actor["id"] == a.seat and run["id"] != r.get("successor")):
            raise Refused("only the supervisor, the bound successor or the operator")
    seats = data["seats"]
    route = routes(seats)
    view = obligations(data, a.seat)
    tree = subtree(seats, a.seat)
    watch = watch_view(data, tree)
    print(line(r))
    for sid, status_, execution in view["children"]:
        kind = (
            "survivor" if r.get("survivors", {}).get(sid) == execution else "lost" if sid in r.get("lost", []) else "-"
        )
        print(f"CHILD|{sid}|{seats[sid]['skill']}|{status_}|execution={execution or '-'}|route={route[sid]}|{kind}")
    for key in view["effects"]:
        e = data["effects"][key]
        by = "successor" if e["seat"] in tree else "issuer"
        print(f"EFFECT|{key}|seat={e['seat']}|kind={e['kind']}|pr={e.get('pr') or '-'}|reconcile={by}")
    for key, status_, _ in view["decisions"]:
        print(f"DECISION|{key}|{status_}")
    for pr, head, owner, _ in view["queue"]:
        print(f"QUEUED|{pr}|{head}|{owner}")
    if view["lease"]:
        print(f"LEASE|{view['lease'][0]}|generation={view['lease'][1]}")
    for sid, prs, issues, terminal, _ in view["assignments"]:
        print(
            f"ASSIGNMENT|{sid}|prs={','.join(map(str, prs)) or '-'}|issues={','.join(map(str, issues)) or '-'}|{terminal}"
        )
    for n, _, _ in view["reviews"]:
        print(f"REVIEW|{n}")
    for sid in sorted({row[0] for row in view["inbox"]}):
        rows = [row for row in view["inbox"] if row[0] == sid]
        open_ = [str(row[1]) for row in rows if row[4] == "open"]
        print(f"INBOX|{sid}|open={','.join(open_[:20]) or '-'}|acknowledged={len(rows) - len(open_)}")
    for row in watch:
        print(row)
    print("UNVERIFIED|waits,schedules,monitors,tasks: prove these with harness evidence")


def parse(argv):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").add_argument("--seat")
    q = sub.add_parser("inventory")
    q.add_argument("--seat", required=True)
    q.add_argument("--operator", action="store_true")
    for name in ("begin", "disable", "abort"):
        q = sub.add_parser(name, allow_abbrev=False)
        q.add_argument("--seat", required=True)
        q.add_argument("--execution", required=True)
        q.add_argument("--operator", action="store_true")
        if name == "begin":
            q.add_argument("--reason", required=True, choices=["model", "harness", "runtime", "update", "other"])
        if name == "disable":
            q.add_argument("--receiver-disabled", action="store_true", required=True)
            q.add_argument("--evidence", required=True, help="shutdown proof or operator confirmation reference")
            q.add_argument("--survivor", action="append", default=[], metavar="SEAT=EXECUTION")
            q.add_argument("--lost", action="append", default=[], metavar="SEAT=EXECUTION")
            q.add_argument("--model", help="the successor's authorized model; default keeps the current one")
            q.add_argument("--effort", help="the successor's authorized effort; default keeps the current one")
    q = sub.add_parser("bind", allow_abbrev=False)
    q.add_argument("--seat", required=True)
    q.add_argument("--execution", required=True, help="the fenced execution")
    q.add_argument("--claim", required=True)
    q.add_argument("--routing-verified", action="store_true", required=True)
    q.add_argument("--model", help="must match the model authorized at disable")
    q.add_argument("--effort", help="must match the effort authorized at disable")
    q = sub.add_parser("attest", allow_abbrev=False)
    q.add_argument("--seat", required=True)
    q.add_argument("--reconciled", action="store_true", required=True)
    q = sub.add_parser("complete", allow_abbrev=False)
    q.add_argument("--seat", required=True)
    q.add_argument("--successor", required=True)
    q.add_argument("--operator", action="store_true")
    return p.parse_args(argv)


def main(argv):
    import aos_binding

    a = parse(argv)
    if a.cmd == "status":
        status(state.read(), a.seat)
        return 0
    if a.cmd == "inventory":
        import aos_mail_store as mail

        with mail.locked() as data:
            inventory(data, a)
        return 0
    rt = aos_binding.runtime(os.environ)
    location = aos_binding.address(rt["thread"]) if a.cmd == "bind" else {}
    root = state.path().parent
    state.read()
    (root / "board").mkdir(exist_ok=True)
    with state.board_lock(root), state.transaction() as data:
        if a.seat not in data["seats"]:
            raise Refused("unknown seat")
        if a.cmd == "bind":
            r, run = bind(data, a, rt, location)
        else:
            r = dict(begin=begin, disable=disable, attest=attest, complete=complete, abort=abort)[a.cmd](data, a)
    if a.cmd == "abort":
        print(f"HANDOFF|{a.seat}|aborted|execution={r['execution']}")
        return 0
    print(line(r))
    if a.cmd == "disable":
        # Pass the claim privately to the successor launch. Never post it.
        print(f"CLAIM|{r['claim']}")
    if a.cmd == "bind":
        print(aos_binding.line(data["seats"][a.seat], run))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Refused as exc:
        print(f"REFUSED|{exc}")
        sys.exit(1)
    except (Broken, ValueError, KeyError, TypeError, OSError, TimeoutError) as exc:
        print(f"INSTRUMENT|{exc}")
        sys.exit(2)

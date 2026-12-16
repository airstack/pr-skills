#!/usr/bin/env python3
"""Bound advisory and ruling requests. No response grants a workflow permission (#237)."""

import argparse
import json
import re
import subprocess
import sys
import time

import aos_binding
import aos_mail_store as mail
import aos_receivers
import aos_state as state
from aos_state import Refused

CLOSED = ("closed", "superseded")


def pending(data, owner_id, pr):
    """A scoped ruling remains open until the requester reconciles the answer."""
    work = data.get("assignments", {}).get(owner_id, {})
    return any(
        row["owner"] == owner_id
        and row["kind"] == "ruling"
        and row["status"] not in CLOSED
        and (row["number"] == pr if row["scope"] == "pr" else row["number"] in work.get("issues", []))
        for row in data.get("decisions", {}).values()
    )


def checked(value):
    if not re.fullmatch(r"[A-Za-z0-9_.:#/-]{1,160}", value):
        raise Refused("use a short decision reference")
    return value


def active_target(data, seat_id):
    if aos_receivers.routes(data["seats"]).get(seat_id) != "unique":
        raise Refused("missing or ambiguous decision receiver")
    return aos_binding.active(data["seats"][seat_id])["id"]


def scope(data, row):
    owner = row["owner"]
    work = data.get("assignments", {}).get(owner)
    import aos_handoff

    if not work or aos_handoff.frozen(data, owner) or row["number"] not in work[row["scope"] + "s"]:
        raise Refused("decision scope changed")
    supervisor = data["seats"][owner]["parent"]
    if row["requester"] not in (owner, supervisor, work["root"]):
        raise Refused("outside decision scope")
    target = data["seats"].get(row["recipient"])
    if (
        not target
        or target["skill"] != "pr-ruler"
        or target["parent"] not in (owner, supervisor, work["root"])
        or target["scope"].get(row["scope"]) != row["number"]
        or not target["executions"]
        or target["executions"][-1]["id"] != row["execution"]
        or (row.get("status", "pending") == "pending" and active_target(data, row["recipient"]) != row["execution"])
    ):
        raise Refused("stale or unauthorized decision receiver")
    return work


def delivery(data, sender_id, target_id, body):
    """Only the fixed wake for a stored request can cross supervision boundaries."""
    if not body.startswith("DECISION|"):
        return False
    row = data.get("decisions", {}).get(body.removeprefix("DECISION|"))
    if not row:
        return False
    try:
        scope(data, row)
        active_target(data, row["requester"])
        active_target(data, row["recipient"])
    except Refused:
        return False
    pair = row["requester"], row["recipient"]
    if row["status"] == "pending" and time.time() < row["deadline"]:
        return (sender_id, target_id) == pair
    return row["status"] in ("answered", "abstained") and (target_id, sender_id) == pair


def check_handoff(data, row):
    """Protect the same three participants as the handoff inventory, even if the subject moved."""
    import aos_handoff

    if not data.get("handoffs"):
        return
    for key in ("requester", "recipient", "owner"):
        aos_handoff.check(data, data["seats"].get(row[key]))
    owner = data["seats"].get(row["owner"], {})
    work = data.get("assignments", {}).get(row["owner"], {})
    aos_handoff.check(
        data,
        pr=row["number"] if row["scope"] == "pr" else None,
        issues=[row["number"]] if row["scope"] == "issue" else work.get("issues", ()),
        lane=owner.get("lane"),
    )


def ask(data, seat, run, args, changes):
    ledger = data.setdefault("decisions", {})
    if args.revision < 1 or not 1 <= args.seconds <= 86400:
        raise Refused("invalid revision or timeout")
    subject = "pr" if args.pr is not None else "issue"
    number = getattr(args, subject)
    if number < 1 or (subject == "issue" and args.head):
        raise Refused("invalid decision scope")
    row = dict(
        owner=args.owner,
        requester=seat["id"],
        recipient=args.to,
        execution=active_target(data, args.to),
        scope=subject,
        number=number,
        head=args.head,
        revision=args.revision,
        question=checked(args.question),
        kind=args.kind,
        ref=checked(args.ref),
    )
    work = scope(data, row)
    check_handoff(data, row)
    active_target(data, seat["id"])
    aos_binding.check_legacy_pause(seat)
    mail.check_locked(data, seat, pr=args.pr, issues=work["issues"], lane=data["seats"][args.owner]["lane"])
    for did, old in ledger.items():
        if old["recipient"] == seat["id"] and old["status"] == "pending":
            raise Refused("no recursive advice")
        if (old["owner"], old["question"]) != (args.owner, args.question):
            continue
        if args.revision < old["revision"]:
            raise Refused("obsolete revision")
        if args.revision == old["revision"]:
            if any(old[k] != v for k, v in row.items()) or old["status"] in CLOSED:
                raise Refused("conflicting or closed question")
            return did, "existing"
        if old["status"] not in CLOSED:
            if old["status"] == "escalated":
                raise Refused("park until escalation reconciled")
            if old["requester"] != seat["id"]:
                raise Refused("wrong requester")
            check_handoff(data, old)
            old["status"] = "superseded"
            changes.append(did)
    did = state.key("d")
    ledger[did] = dict(**row, createdBy=run["id"], status="pending", deadline=int(time.time()) + args.seconds)
    return did, "new"


def update(data, seat, run, args):
    row = data.get("decisions", {}).get(args.id)
    sid = seat["id"]
    if not row or sid not in (row["requester"], row["recipient"]):
        raise Refused("unknown or inaccessible decision")
    if args.cmd != "status":
        check_handoff(data, row)
    if args.cmd in ("escalate", "close"):
        if sid != row["requester"] or row["status"] in CLOSED:
            raise Refused("wrong requester or closed decision")
        if args.cmd == "escalate" and row["status"] == "escalated":
            raise Refused("already escalated: park")
        row.update(status="escalated" if args.cmd == "escalate" else "closed", resolution=checked(args.ref))
        return args.id, row["status"]
    scope(data, row)
    if row["status"] in CLOSED or (row["status"] == "pending" and time.time() >= row["deadline"]):
        raise Refused("obsolete or timed out: refresh or escalate")
    if args.cmd == "status":
        return args.id, row["status"]
    if sid != row["recipient"] or run["id"] != row["execution"] or row["status"] != "pending":
        raise Refused("wrong recipient or already answered")
    if args.revision != row["revision"] or args.kind != row["kind"]:
        raise Refused("wrong revision or authority")
    row.update(status="abstained" if args.abstain else "answered", response=checked(args.ref))
    return args.id, row["status"]


def check_head(data, pr, head):
    if not pr:
        return
    if not re.fullmatch(r"[0-9a-f]{40}", head or ""):
        raise Refused("exact PR head required")
    result = subprocess.run(
        ["gh", "pr", "view", str(pr), "-R", data["repository"], "--json", "headRefOid,state"],
        capture_output=True,
        timeout=20,
        check=True,
    )
    view = json.loads(result.stdout)
    if view["state"] != "OPEN" or view["headRefOid"] != head:
        raise Refused("stale decision head")


def main(argv):
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="cmd", required=True)
    for name in ("ask", "reply", "status", "escalate", "close"):
        q = commands.add_parser(name)
        if name == "ask":
            for key in ("owner", "to", "question"):
                q.add_argument("--" + key, required=True)
            subject = q.add_mutually_exclusive_group(required=True)
            subject.add_argument("--pr", type=int)
            subject.add_argument("--issue", type=int)
            q.add_argument("--head")
            q.add_argument("--seconds", type=int, default=600)
        else:
            q.add_argument("id")
        if name == "reply":
            q.add_argument("--abstain", action="store_true")
        if name in ("ask", "reply"):
            q.add_argument("--revision", type=int, required=True)
            q.add_argument("--kind", choices=["advice", "ruling"], required=True)
        if name != "status":
            q.add_argument("--ref", required=True)
    args = p.parse_args(argv)
    # Pin the subject before the external read. IDs never change subject.
    data = state.read()
    seat, run = aos_binding.resolve(data, write=True)
    if args.cmd == "ask":
        check_head(data, args.pr, args.head)
    elif args.cmd in ("reply", "status"):
        row = data.get("decisions", {}).get(args.id)
        if not row or seat["id"] not in (row["requester"], row["recipient"]):
            raise Refused("unknown or inaccessible decision")
        if row["scope"] == "pr":
            check_head(data, row["number"], row["head"])
    changes = []

    def capture(committed):
        import aos_activity as log

        for key in changes:
            row = committed["decisions"][key]
            transition = row["status"]
            log.record(
                committed,
                actor,
                execution,
                "decision",
                f"{key}:{transition}",
                decision=log.digest([committed["activity"]["generation"], key]),
                transition=transition,
                authority=row["kind"],
                revision=row["revision"],
                head=row["head"],
                **{row["scope"]: row["number"]},
            )

    with mail.locked() if args.cmd == "status" else state.transaction(activity=capture) as locked:
        actor, execution = aos_binding.resolve(locked, write=True)
        if run["id"] != execution["id"]:
            raise Refused("execution changed")
        if args.cmd == "ask":
            did, event = ask(locked, actor, execution, args, changes)
        else:
            did, event = update(locked, actor, execution, args)
        if args.cmd != "status" and event != "existing":
            changes.append(did)
        r = locked["decisions"][did]
        line = (
            f"DECISION|{did}|{event}|{r['kind']}|{r['scope']}={r['number']}|revision={r['revision']}"
            f"|head={r['head'] or '-'}|ref={r['ref']}|response={r.get('response', '-')}"
        )
    print(line)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Refused as exc:
        print(f"REFUSED|{exc}", file=sys.stderr)
        sys.exit(1)
    except (ValueError, KeyError, TypeError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
        print(f"INSTRUMENT|{exc}", file=sys.stderr)
        sys.exit(2)

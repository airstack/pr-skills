#!/usr/bin/env python3
"""Intent/receipt boundary for non-atomic fleet effects. Never replay an ambiguous write."""

import argparse
import hashlib
import json
import sys

import aos_binding
import aos_mail_store
import aos_state as state

KINDS = ("launch", "cancel", "monitor", "wake", "draft", "post", "commit", "push", "ready", "update", "merge")
ACTIONS = {"commit": ["commit"], "push": ["push"], "ready": ["ready"], "update": ["commit", "push"], "merge": ["merge"]}


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def assignment(data, seat):
    while seat["id"] not in data.get("assignments", {}) and seat.get("parent"):
        seat = data["seats"][seat["parent"]]
    return seat["id"]


def prepare(data, seat, run, kind, target, revision, round_no, payload="", pr=None):
    owner = assignment(data, seat)
    if data.get("assignments", {}).get(owner, {}).get("frozen"):
        raise state.Refused("assignment frozen")
    if kind not in KINDS or not target or not revision or round_no < 0:
        raise state.Refused("invalid effect")
    if kind != "cancel":
        aos_binding.check_legacy_pause(seat)
        aos_mail_store.check_locked(data, seat, ACTIONS.get(kind, ()), pr=pr)
    key = digest(owner, kind, target, revision, round_no)
    records = data.setdefault("effects", {})
    prior = records.get(key)
    fingerprint = digest(payload, pr)
    if prior:
        if prior["payload"] != fingerprint or prior["seat"] != seat["id"]:
            raise state.Refused("effect key reused")
        if prior["state"] != "absent":
            raise state.Refused(f"effect {prior['state']}|{key}")
    if sum(r["owner"] == owner and r["state"] == "pending" for r in records.values()) >= 256:
        raise state.Refused("reconcile pending effects")
    records[key] = dict(
        owner=owner,
        seat=seat["id"],
        execution=run["id"],
        state="pending",
        kind=kind,
        target=digest(target),
        revision=digest(revision),
        payload=fingerprint,
        round=round_no,
        pr=pr,
    )
    return key


def reconcile(data, seat, run, key, outcome, receipt):
    r = data.get("effects", {}).get(key)
    if not r or not receipt or outcome not in ("absent", "done"):
        raise state.Refused("unknown intent or missing evidence")
    import aos_handoff

    handoff = aos_handoff.covering(data, r["seat"]) or {}
    successor = handoff.get("seat") == seat["id"] and handoff.get("successor") == run["id"]
    if seat["id"] != r["seat"] and seat["id"] != data["seats"][r["seat"]].get("parent") and not successor:
        raise state.Refused("outside assignment")
    if r["state"] != "pending":
        if r["state"] == outcome and r["receipt"] == digest(receipt):
            return
        raise state.Refused("effect already reconciled")
    r.update(state=outcome, receipt=digest(receipt), resolvedBy=run["id"])


def begin(kind, target, revision, payload="", pr=None):
    if not state.path().exists() or not state.read().get("roots"):
        return "-"
    with state.transaction() as d:
        return prepare(d, *aos_binding.resolve(d, write=True), kind, target, revision, 0, payload, pr)


def finish(key, receipt):
    if key == "-":
        return
    with state.transaction() as d:
        reconcile(d, *aos_binding.resolve(d, write=True), key, "done", receipt)


def main():
    p = argparse.ArgumentParser()
    cmd = p.add_subparsers(dest="command", required=True)
    cmd.add_parser("pending").add_argument("--seat")
    q = cmd.add_parser("prepare")
    q.add_argument("kind", choices=KINDS)
    q.add_argument("target")
    q.add_argument("--revision", required=True)
    q.add_argument("--round", type=int, default=0)
    q.add_argument("--payload", default="")
    q.add_argument("--pr", type=int)
    q = cmd.add_parser("reconcile")
    q.add_argument("key")
    q.add_argument("--outcome", choices=("done", "absent"), required=True)
    q.add_argument("--receipt", required=True)
    q = cmd.add_parser("post")
    q.add_argument("number", type=int)
    q.add_argument("action")
    q.add_argument("head")
    q.add_argument("file")
    q = cmd.add_parser("posted")
    q.add_argument("key")
    q.add_argument("receipt")
    a = p.parse_args()
    if a.command == "pending":
        from aos_inbox import descendants

        d = state.read()
        actor, _ = aos_binding.resolve(d, write=True)
        tree = descendants(d["seats"], actor["id"])
        if a.seat and a.seat not in tree:
            raise state.Refused("outside supervision")
        for key, row in d.get("effects", {}).items():
            sid = row["seat"]
            if row["state"] == "pending" and sid in tree and (not a.seat or sid == a.seat):
                print(
                    f"PENDING|{key}|seat={sid}|kind={row['kind']}|pr={row.get('pr') or '-'}|round={row['round']}|revision={row['revision']}"
                )
        return
    if a.command == "post":
        with open(a.file, "rb") as f:
            payload = hashlib.sha256(f.read()).hexdigest()
        print(begin("post", f"{a.number}/{a.action}", digest(a.head, payload), payload, a.number))
        return
    if a.command == "posted":
        finish(a.key, a.receipt)
        return
    with state.transaction() as d:
        seat, run = aos_binding.resolve(d, write=True)
        if a.command == "prepare":
            key = prepare(d, seat, run, a.kind, a.target, a.revision, a.round, a.payload, a.pr)
        else:
            reconcile(d, seat, run, a.key, a.outcome, a.receipt)
            key = a.key
    print("EFFECT|" + key)


if __name__ == "__main__":
    try:
        main()
    except state.Refused as exc:
        print(f"REFUSED|{exc}", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"INSTRUMENT|{exc}", file=sys.stderr)
        sys.exit(2)

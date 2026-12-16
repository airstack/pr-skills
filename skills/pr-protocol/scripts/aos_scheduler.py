#!/usr/bin/env python3
"""Fleet admission, reservation and placement. Advisory reads never create seats."""

import argparse
import hashlib
import subprocess
import sys
import time

import aos_binding as binding
import aos_handoff
import aos_mail_store as mail
import aos_runtime
import aos_state as state
from aos_state import Refused

ROOT = {"pr-director": "director", "pr-coordinator": "queue", "pr-work-on-issue": "item"}
WORK = ("issues", "prs")


def overlaps(record, work):
    return any(set(record[k]).intersection(work[k]) for k in WORK)


def admit(data, kind, issues=(), prs=()):
    roots = data.get("roots", {})
    seats = data["seats"]
    work = dict(issues=issues, prs=prs)
    lease = data.get("landing", {}).get("lease") or {}
    if any(type(n) != int or n <= 0 for k in WORK for n in work[k]):
        raise Refused("invalid work scope")
    if kind == "status":
        return "status", "-"
    if kind == "merge" and len(prs) != 1:
        raise Refused("name one PR")
    if kind == "item" and not (prs or issues):
        raise Refused("name the issue or PR")
    if kind == "director" and not aos_runtime.t3_on():
        raise Refused("director needs T3")
    # Include receivers from earlier installations. An empty new queue does
    # not prove that there is no incumbent.
    for sid, s in seats.items():
        if s.get("status") not in ("assigned", "active"):
            continue
        if s["skill"] == "pr-merger" and sid != lease.get("merger"):
            return "stop", sid
        if s["skill"] in ROOT and not s.get("parent") and sid not in roots:
            return "stop", sid
    hits = {r for r, row in roots.items() if row["kind"] != "item" or overlaps(row, work)}
    hits.update(a["root"] for a in data.get("assignments", {}).values() if overlaps(a, work))
    if len(hits) > 1:
        return "stop", "conflict"
    if hits:
        root = hits.pop()
        row = roots[root]
        seat = seats[root]
        if not binding.active(seat) or seat["status"] != "active" or kind in ("director", "queue"):
            return "stop", root
        binding.check_legacy_pause(seat)
        mail.check_locked(data, seat, ("merge",) if kind == "merge" else (), pr=prs[0] if prs else None, issues=issues)
        return ("refer" if row["kind"] == "director" else "back"), root
    if roots and kind in ("director", "queue"):
        return "stop", "drain"
    if kind == "merge":
        if lease and not (
            lease.get("phase") == "offered" and type(lease.get("until")) is int and time.time() >= lease["until"]
        ):
            return "stop", lease.get("merger") or lease.get("root") or "lease"
        # An ineligible entry cannot monopolize the standalone path. Its own
        # PR and linked issues remain reserved, including during recovery.
        for row in data.get("landing", {}).get("queue", ()):
            if row["pr"] in prs or set(issues).intersection(row["issues"]):
                return "stop", row["owner"]
        if binding.legacy_paused():
            raise Refused("director paused")
        mail.check_locked(data, dict(id="-"), ("merge",), pr=prs[0], issues=issues)
        return "merge", "-"
    return "start", "-"


def admission(kind, issues, prs):
    # Fetch links only when a standalone merge might overlap an issue
    # reservation or hold. Re-evaluate after the network call under lock.
    with mail.locked() as d:
        action, sid = admit(d, kind, issues, prs)
        need_links = action == "merge" and (
            d.get("inbox")
            or any(r["issues"] for r in d.get("roots", {}).values())
            or any(r["issues"] for r in d.get("landing", {}).get("queue", []))
        )
    if need_links:
        issues = sorted(set(issues + mail.linked_issues(prs[0])))
        with mail.locked() as d:
            action, sid = admit(d, kind, issues, prs)
    return d, action, sid


def register(data, seat):
    sid = seat["id"]
    kind = ROOT[seat["skill"]]
    work = {k: seat.get(k, []) for k in WORK}
    choice, existing = admit(data, kind, **work)
    if choice != "start":
        raise Refused(f"ADMIT|{choice}|seat={existing}")
    data.setdefault("roots", {})[sid] = dict(kind=kind, **work)


def reserve(data, seat):
    parent = data["seats"][seat["parent"]]
    root = parent.get("parent") or parent["id"]
    row = data["roots"][root]
    work = {k: seat.get(k, []) for k in WORK}
    if not any(work.values()):
        raise Refused("owner needs reserved work")
    if row["kind"] == "item" and any(set(work[k]) - set(row[k]) for k in WORK):
        raise Refused("outside root reservation")
    if any(overlaps(r, work) for sid, r in data["roots"].items() if sid != root):
        raise Refused("other root owns work")
    assignments = data.setdefault("assignments", {})
    if any(overlaps(a, work) for a in assignments.values()):
        raise Refused("already reserved")
    if row["kind"] == "item":
        if any(a["root"] == root for a in assignments.values()):
            raise Refused("single assignment only")
        for k in WORK:
            row[k] = sorted(set(row[k] + work[k]))
    assignments[seat["id"]] = dict(root=root, terminal=seat["scope"]["terminal"], **work)


def permission(data, actor, skill, request, scope):
    sid = actor["id"]
    role = actor["skill"]
    if skill in ("pr-director", "pr-work-on-issue"):
        raise Refused("root role only")
    if skill == "pr-designer" and data.get("roots") and role != "pr-director":
        raise Refused("director assigns designers")
    if skill == "pr-coordinator" and (role != "pr-director" or not scope.get("lane")):
        raise Refused("director assigns a lane")
    if skill == "pr-owner":
        if role not in ROOT or (sid not in data.get("roots", {}) and actor["parent"] not in data.get("roots", {})):
            raise Refused("scheduler required")
        if "terminal" not in scope:
            raise Refused("specify --terminal build, review or land")
    if skill == "pr-merger":
        lease = data.get("landing", {}).get("lease") or {}
        if (
            sid not in data.get("roots", {})
            or lease.get("phase") != "launching"
            or lease["root"] != sid
            or request != "landing:" + lease["generation"]
        ):
            raise Refused("claim the landing offer")
    if role == "pr-owner":
        a = data["assignments"].get(sid)
        if not a or aos_handoff.frozen(data, sid):
            raise Refused("owner needs reconciliation")
        if skill in ("pr-implementer", "pr-reviewer"):
            if scope.get("pr") not in a["prs"] or not set(
                [scope["issue"], *scope.get("additionalIssues", [])] if scope.get("issue") else []
            ).issubset(a["issues"]):
                raise Refused("outside owner assignment")
            # A narrower brief must never discard a linked issue's controls.
            if a["issues"]:
                scope["issue"] = a["issues"][0]
                if len(a["issues"]) > 1:
                    scope["additionalIssues"] = a["issues"][1:]
            if skill == "pr-implementer" and a["terminal"] == "review":
                raise Refused("review only")
    elif skill == "pr-implementer" and data.get("roots"):
        raise Refused("writer requires owner")


def release(data, sid):
    from aos_inbox import descendants

    roots = data.get("roots", {})
    assignments = data.get("assignments", {})
    if sid not in roots and sid not in assignments and data["seats"][sid]["skill"] != "pr-coordinator":
        return
    aos_handoff.check_idle(data, sid)
    tree = descendants(data["seats"], sid)
    for child in sorted(tree - {sid}):
        row = data["seats"][child]
        if row.get("status") in ("active", "assigned"):
            raise Refused("stop dependent receivers first. " + binding.cleanup_hint(row))
    landing = data.get("landing", {})
    if any(row["owner"] in tree for row in landing.get("queue", [])) or (landing.get("lease") or {}).get("root") == sid:
        raise Refused("landing outstanding")
    if any(r["seat"] in tree and r["state"] == "pending" for r in data.get("effects", {}).values()):
        raise Refused("reconcile pending effects")
    if any(
        r["owner"] in tree and r["status"] not in ("closed", "superseded") for r in data.get("decisions", {}).values()
    ):
        raise Refused("reconcile open decisions")
    for key, r in list(data.get("effects", {}).items()):
        if r["seat"] in tree:
            del data["effects"][key]
    assignments.pop(sid, None)
    roots.pop(sid, None)


def placement(role, child, t3, harness, nested, parallel, direct):
    if role == "pr-director":
        if not t3:
            raise Refused("director needs T3")
        if child in ("pr-coordinator", "pr-owner", "pr-designer"):
            return "thread", "direct", "parallel" if parallel else "serial"
    if role == "pr-owner" and not (t3 and nested):
        return "parent", "relay", "serial"
    return (
        "delegate_task" if t3 else "Agent" if harness == "claude" else "subagent",
        "direct" if direct else "relay",
        "parallel" if parallel and (t3 or harness in ("claude", "codex")) else "serial",
    )


def referral(data, seat, thread, turn, payload):
    if seat["skill"] != "pr-director" or seat["id"] not in data.get("roots", {}):
        raise Refused("director required")
    if not all(s.strip() for s in (thread, turn, payload)):
        raise Refused("incomplete referral")
    key = hashlib.sha256((thread + "\0" + turn).encode()).hexdigest()
    digest = hashlib.sha256(payload.encode()).hexdigest()
    ledger = data.setdefault("referrals", {})
    if key in ledger:
        if ledger[key] != digest:
            raise Refused("conflicting referral")
        return "duplicate"
    ledger[key] = digest
    return "accepted"


def overview(data):
    from aos_receivers import routes

    route = routes(data["seats"])
    paused = binding.legacy_paused()
    with mail.database(data) as db:
        slots = list(db.execute("SELECT scope,target,slot FROM live WHERE op='control'")) if db else []
    pending = sum(r["state"] == "pending" for r in data.get("effects", {}).values())
    asks = sum(r["status"] not in ("closed", "superseded") for r in data.get("decisions", {}).values())
    age = int(max(0, time.time() - state.path().stat().st_mtime))
    print(
        f"OVERVIEW|age_s={age}|paused={int(paused or ('fleet', '*', 'pause') in slots)}|controls={len(slots)}|pending={pending}|decisions={asks}"
    )
    for sid, row in list(data.get("roots", {}).items())[:10]:
        print(f"ROOT|{sid}|{row['kind']}|route={route[sid]}")
    for sid, a in list(data.get("assignments", {}).items())[:10]:
        prs = ','.join(map(str, a["prs"][:10])) or '-'
        print(f"OWNER|{sid}|root={a['root']}|prs={prs}|terminal={a['terminal']}|frozen={int(a.get('frozen', False))}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("admit")
    q.add_argument("kind", choices=["status", "merge", "item", "queue", "director"])
    for k in WORK:
        q.add_argument("--" + k[:-1], type=int, action="append", default=[])
    q = sub.add_parser("placement")
    q.add_argument("role")
    for flag in ("nested", "parallel", "direct"):
        q.add_argument("--" + flag, action="store_true")
    q = sub.add_parser("refer")
    for flag in ("thread", "turn", "digest"):
        q.add_argument("--" + flag, required=True)
    q.add_argument("--verified", action="store_true", required=True)
    q = sub.add_parser("recover")
    for flag in ("owner", "execution"):
        q.add_argument("--" + flag, required=True)
    q.add_argument("--reconciled", action="store_true", required=True)
    sub.add_parser("next").add_argument("--pr", type=int)
    a = p.parse_args()
    if a.cmd == "admit":
        if not state.managed():
            if a.kind not in ("merge", "status"):
                raise Refused("setup required")
            d = {"seats": {}}
            action, sid = admit(d, a.kind, a.issue, a.pr)
        else:
            d, action, sid = admission(a.kind, a.issue, a.pr)
        landing = d.get("landing", {})
        lease = landing.get("lease") or {}
        reason = ""
        if action == "stop":
            reason = "|reason=" + ("merger-" + lease["phase"] if lease else "existing-reservation-or-receiver")
        print(
            f"ADMIT|{action}|seat={sid}|roots={len(d.get('roots', {}))}|owners={len(d.get('assignments', {}))}|queue={len(landing.get('queue', []))}|merger={lease.get('merger') or '-'}|phase={lease.get('phase', 'idle')}{reason}"
        )
        if a.kind == "status" and "fleet" in d:
            with mail.locked() as current:
                overview(current)
        return int(action == "stop")
    if a.cmd == "recover":
        with state.transaction() as data:
            supervisor, _ = binding.resolve(data, write=True)
            seat = data["seats"].get(a.owner)
            if not seat or seat["parent"] != supervisor["id"] or (binding.active(seat) or {}).get("id") != a.execution:
                raise Refused("stale or foreign assignment")
            aos_handoff.check_idle(data, a.owner)
            data["assignments"][a.owner].pop("frozen", None)
        print("RECOVERED|" + a.owner)
    elif a.cmd == "refer":
        with state.transaction() as d:
            result = referral(d, binding.resolve(d, write=True)[0], a.thread, a.turn, a.digest)
        print("REFERRAL|" + result)
    elif a.cmd == "placement":
        data = state.read()
        seat, _ = binding.resolve(data)
        if seat["skill"] == "pr-owner" and data["seats"][seat["parent"]]["skill"] == "pr-director":
            a.nested = True
        how, route, capacity = placement(
            seat["skill"], a.role, aos_runtime.t3_on(), aos_runtime.harness(), a.nested, a.parallel, a.direct
        )
        print(f"PLACE|{how}|delivery={route}|capacity={capacity}|recovery=reconcile")
    else:
        from aos_next import show

        show(a.pr)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Refused as exc:
        print(f"ADMIT|stop|reason={exc}")
        sys.exit(1)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(f"INSTRUMENT|{exc}")
        sys.exit(2)

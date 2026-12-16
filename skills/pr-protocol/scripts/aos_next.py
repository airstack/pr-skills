"""Small advisory owner and merger reads. Never substitute advice for a write gate."""

import json
import os
import time
import re
import subprocess
from pathlib import Path
import aos_binding
import aos_state as state
import aos_review
import aos_mail_store as mail


def status(pr):
    p = subprocess.run(
        ["bash", str(Path(__file__).with_name("aos-status.sh")), str(pr)], capture_output=True, text=True, timeout=120
    )
    if p.returncode:
        raise ValueError("status unavailable")
    result = {}
    for line in p.stdout.splitlines():
        key, sep, value = line.partition(": ")
        if sep and key in {"HEAD", "SIGNOFF", "CLAIM", "VERDICT", "READY", "FINDINGS", "HOLD", "NOTES"}:
            if key in result:
                raise ValueError("duplicate status")
            result[key] = value
    if len(result) != 8 or not re.fullmatch("[a-f0-9]{40} (OPEN|MERGED|CLOSED)", result["HEAD"]):
        raise ValueError("incomplete status")
    return result


def observe(data, work, pr):
    repo = data["repository"]
    if aos_review.command("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip() != repo:
        raise state.Refused("wrong checkout repository")
    facts = status(pr)
    head, phase = facts["HEAD"].split()
    plan = data.get("reviews", {}).get(str(pr))
    if phase == "OPEN" and plan and plan["head"] == head:
        if plan["owner"] == aos_review.owner_of(data, pr):
            facts["revision"] = aos_review.inputs(data, work, pr, head)["revision"]
    view = json.loads(
        aos_review.command("gh", "pr", "view", str(pr), "-R", repo, "--json", "headRefOid,state,mergeable")
    )
    if view["headRefOid"] != head or view["state"] != phase:
        raise state.Refused("PR changed during observation")
    if phase == "OPEN" and view.get("mergeable") not in ("MERGEABLE", "CONFLICTING", "UNKNOWN"):
        raise ValueError("missing mergeability")
    facts["mergeable"] = view.get("mergeable")
    return facts


def local_block(data, actor, owner, pr):
    import aos_decisions

    import aos_handoff

    if aos_handoff.frozen(data, owner):
        return "WAIT", "frozen"
    if any(
        (r["owner"] == owner or r["seat"] == actor["id"]) and r["state"] == "pending"
        for r in data.get("effects", {}).values()
    ):
        return "RECONCILE", "pending-effect"
    if aos_decisions.pending(data, owner, pr):
        return "WAIT", "ruling"
    return None


def decide(data, actor, pr, facts):
    sid = actor["id"]
    a = data["assignments"][sid]
    if blocked := local_block(data, actor, sid, pr):
        return blocked
    if not pr:
        return "DRAFT", "reserved"
    head, phase = facts["HEAD"].split()
    if phase != "OPEN":
        return "CLEANUP", phase
    if facts["HOLD"].startswith("standing"):
        return "WAIT", "hold"
    if facts["CLAIM"] != "none" and any(agent != sid for agent in re.findall(r"agent=(\S+)", facts["CLAIM"])):
        return "WAIT", "other-claim"
    plan = data.get("reviews", {}).get(str(pr))
    if plan and plan["head"] != head and a["terminal"] != "build":
        return "REVIEW", "changed-head"
    if not facts["FINDINGS"].startswith("open=none "):
        return ("REPORT" if a["terminal"] == "review" else "FIX"), "open-findings"
    # aos-status emits "ci=<check name> <state>" when one named check is not green.
    ci = facts["SIGNOFF"].partition("ci=")[2].partition(" checks=[")[0].split()
    if not ci:
        raise ValueError("missing CI state")
    if ci[-1] in ("PENDING", "IN_PROGRESS", "QUEUED", "WAITING", "REQUESTED"):
        return "WAIT", "ci"
    if ci[-1] in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"):
        return "INVESTIGATE", "ci"
    if a["terminal"] == "build":
        return "BUILD", "handoff-when-ready"
    if plan and plan["revision"] != facts.get("revision"):
        return "REVIEW", "changed-inputs"
    if not plan and a["terminal"] == "land" and facts["VERDICT"] == "none" and facts["CLAIM"] == "none":
        return "INSPECT", "implementation-or-review"
    try:
        aos_review.verify(data, sid, pr, head)
    except state.Refused:
        return "REVIEW", "verify-readers"
    if "REOPENED" in facts["SIGNOFF"] or facts["READY"].startswith("no activity since signoff"):
        return "REVIEW", "new-feedback"
    if facts.get("NOTES", "none") != "none":
        return "INSPECT", "unresolved-notes"
    if facts["READY"] == "yes":
        if a["terminal"] != "land":
            return "REPORT", "review-only"
        if facts.get("mergeable") == "CONFLICTING":
            return "FIX", "merge-conflict"
        if facts.get("mergeable") != "MERGEABLE":
            return "WAIT", "mergeability"
        if any(
            x["owner"] == sid and x["pr"] == pr and x["head"] == head for x in data.get("landing", {}).get("queue", [])
        ):
            return "WAIT", "queued"
        return "ENQUEUE", "verified"
    if facts["READY"] == "no signoff tag absent":
        return "SIGNOFF", "verified"
    return "WAIT", "verify-gates"


def grant(data, seat, run, pr):
    landing = data.get("landing", {})
    lease = landing.get("lease") or {}
    if not (
        lease.get("phase") == "active"
        and lease["merger"] == seat["id"]
        and lease["execution"] == run["id"]
        and lease["root"] == seat["parent"]
        and lease["generation"] == os.environ.get("AOS_LANDING_GENERATION")
        and time.time() < lease["until"]
        and (pr is None or pr == lease["pr"])
        and (lease["drain"] or [lease["pr"], lease["head"]] in lease["batch"])
    ):
        raise state.Refused("no current merger grant")
    rows = [r for r in landing["queue"] if r["pr"] == lease["pr"]]
    if len(rows) != 1 or any(rows[0][k] != lease[k] for k in ("root", "head")):
        raise state.Refused("queue changed")
    row = rows[0]
    work = data.get("assignments", {}).get(row["owner"])
    if (
        not work
        or work["root"] != lease["root"]
        or lease["pr"] not in work["prs"]
        or work["terminal"] != "land"
        or sorted(work["issues"]) != row["issues"]
        or data["seats"][row["owner"]]["lane"] != row["lane"]
    ):
        raise state.Refused("landing assignment changed")
    return row


def merger_next(data, seat, run, row, facts, red):
    from board_landing import Queue

    owner = data["seats"][row["owner"]]
    if any(e["state"] == "pending" and e["seat"] == seat["id"] for e in data.get("effects", {}).values()):
        return "RECONCILE", "pending-effect"
    action, reason = decide(data, owner, row["pr"], facts)
    if action in ("WAIT", "RECONCILE") and reason not in ("queued", "verify-gates"):
        return action, reason
    if action == "CLEANUP":
        return "RECONCILE", reason
    if facts["HEAD"].split()[0] != row["head"]:
        return "RETURN", "changed-head"
    if reason != "queued":
        return "RETURN", reason
    queue = Queue(data, seat, run, red, time.time())
    if next(queue.eligible(), None) != row:
        return "WAIT", "eligibility"
    return "PREFLIGHT", "current-grant"


def show(pr):
    d = state.read()
    actor, run = aos_binding.resolve(d, write=True)
    merger = actor["skill"] == "pr-merger"
    row = grant(d, actor, run, pr) if merger else None
    owner = row["owner"] if row else actor["id"]
    if row:
        pr = row["pr"]
    a = d.get("assignments", {}).get(owner)
    if not a or (not merger and actor["skill"] != "pr-owner") or (pr is not None and pr not in a["prs"]):
        raise state.Refused("assigned owner required")
    output = []
    for n in [pr] if pr else a["prs"] or [None]:
        blocked = local_block(d, actor, owner, n)
        facts = observe(d, a, n) if n and not blocked else {}
        red = None
        if merger and not blocked:
            from board_core import home, Instrument

            try:
                path = home(create=False) / "board" / "main-red.json"
                red = json.loads(path.read_text())
                if not isinstance(red, dict) or not red:
                    raise ValueError("invalid main-red record")
            except Instrument as exc:
                raise ValueError("board state unavailable") from exc
            except FileNotFoundError:
                pass
        with mail.locked() as data:
            seat, current = aos_binding.resolve(data, write=True)
            if seat["id"] != actor["id"] or current["id"] != run["id"] or data["assignments"].get(owner) != a:
                raise state.Refused("assignment changed")
            if data.get("reviews", {}).get(str(n)) != d.get("reviews", {}).get(str(n)):
                raise state.Refused("review changed during observation")
            aos_binding.check_legacy_pause(seat)
            mail.check_locked(
                data, seat, ("merge",) if merger else (), pr=n, issues=a["issues"], lane=row["lane"] if row else None
            )
            if merger and grant(data, seat, current, n) != row:
                raise state.Refused("landing changed during observation")
            if current_block := local_block(data, seat, owner, n):
                action, reason = current_block
            elif blocked:
                raise state.Refused("obligation changed during observation")
            elif merger:
                action, reason = merger_next(data, seat, current, row, facts, red)
            else:
                action, reason = decide(data, seat, n, facts)
            output.append(f"NEXT|{action}|pr={n or '-'}|head={facts.get('HEAD', '-').split()[0]}|reason={reason}")
    print("\n".join(output))

"""Small advisory owner reads. Never substitute advice for a write gate."""

import re
import subprocess
from pathlib import Path
import aos_binding
import aos_state as state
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
        if sep and key in {"HEAD", "SIGNOFF", "CLAIM", "VERDICT", "READY", "FINDINGS", "HOLD"}:
            if key in result:
                raise ValueError("duplicate status")
            result[key] = value
    if len(result) != 7 or not re.fullmatch("[a-f0-9]{40} (OPEN|MERGED|CLOSED)", result["HEAD"]):
        raise ValueError("incomplete status")
    return result


def decide(data, actor, pr, facts):
    import aos_review
    import aos_decisions

    sid = actor["id"]
    a = data["assignments"][sid]
    if a.get("frozen"):
        return "WAIT", "frozen"
    if any(r["owner"] == sid and r["state"] == "pending" for r in data.get("effects", {}).values()):
        return "RECONCILE", "pending-effect"
    if aos_decisions.pending(data, sid, pr):
        return "WAIT", "ruling"
    if not pr:
        return "DRAFT", "reserved"
    head, phase = facts["HEAD"].split()
    if phase != "OPEN":
        return "CLEANUP", phase
    if facts["HOLD"].startswith("standing"):
        return "WAIT", "hold"
    if facts["CLAIM"] != "none" and any(agent != sid for agent in re.findall(r"agent=(\S+)", facts["CLAIM"])):
        return "WAIT", "other-claim"
    if not facts["FINDINGS"].startswith("open=none "):
        return ("REPORT" if a["terminal"] == "review" else "FIX"), "open-findings"
    if "ci=FAILURE" in facts["SIGNOFF"]:
        return "INVESTIGATE", "ci"
    if a["terminal"] == "build":
        return "BUILD", "handoff-when-ready"
    plan = data.get("reviews", {}).get(str(pr))
    if not plan and a["terminal"] == "land" and facts["VERDICT"] == "none" and facts["CLAIM"] == "none":
        return "INSPECT", "implementation-or-review"
    try:
        aos_review.verify(data, sid, pr, head)
    except state.Refused:
        return "REVIEW", "verify-readers"
    if facts["READY"] == "yes":
        if a["terminal"] != "land":
            return "REPORT", "review-only"
        # A fold changes the issues at the same head: the old row is no longer eligible, so enqueue again.
        if any(
            x["owner"] == sid and x["pr"] == pr and x["head"] == head and x["issues"] == sorted(a["issues"])
            for x in data.get("landing", {}).get("queue", [])
        ):
            return "WAIT", "queued"
        return "ENQUEUE", "verified"
    if facts["READY"] == "no signoff tag absent":
        return "SIGNOFF", "verified"
    return "WAIT", "verify-gates"


def show(pr):
    d = state.read()
    actor, run = aos_binding.resolve(d)
    a = d.get("assignments", {}).get(actor["id"])
    if not a or (pr is not None and pr not in a["prs"]):
        raise state.Refused("assigned owner required")
    for n in [pr] if pr else a["prs"] or [None]:
        facts = status(n) if n else {}
        with mail.locked() as data:
            seat, current = aos_binding.resolve(data)
            if current["id"] != run["id"] or data["assignments"].get(actor["id"]) != a:
                raise state.Refused("assignment changed")
            mail.check_locked(data, seat, pr=n, issues=a["issues"])
            action, reason = decide(data, seat, n, facts)
            print(f"NEXT|{action}|pr={n or '-'}|head={facts.get('HEAD', '-').split()[0]}|reason={reason}")

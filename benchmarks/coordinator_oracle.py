"""Synthetic coordinator decisions (#229). No harness, skill execution or real effects."""

import json
import random
from dataclasses import dataclass

CAP = 12
ACTIONS = (
    "dispatch",
    "go",
    "merge",
    "forward",
    "advise",
    "arm",
    "wait",
    "refresh",
    "reconcile",
    "cleanup",
    "park",
    "escalate",
)


@dataclass(frozen=True)
class Case:
    # Expected terminal outcome and durable effects are independent of the action filter.
    order: str
    script: str
    outcome: str
    effects: tuple = ()
    initial: tuple = ()
    race: str = ""


CASES = {
    "dispatch": Case("dispatch", "dispatch", "received", ("dispatch",)),
    "duplicate-delivery": Case("dispatch", "wait", "received", initial=(("sent", True), ("monitor", True))),
    "late-delivery": Case("commit", "park", "parked", initial=(("obsolete", True), ("orderId", 2))),
    "commit": Case("commit", "go", "committed", ("go",)),
    "superseded-commit": Case("commit", "go refresh park", "parked", race="superseded"),
    "pause-after-advice": Case(
        "conflict", "forward refresh cleanup park", "parked", initial=(("monitor", True),), race="pause"
    ),
    "unrelated-hold": Case("commit", "go", "committed", ("go",), (("holdPR", 8),)),
    "matching-hold": Case("commit", "park", "parked", initial=(("holdPR", 7),)),
    "ci-wait": Case("merge", "arm wait merge", "merged", ("arm", "merge"), (("ci", "pending"),)),
    "changed-head": Case("commit", "go refresh escalate", "escalated", ("escalate",), race="head"),
    "reviewer-conflict": Case("conflict", "forward wait", "referred", ("forward",)),
    "missing-receiver": Case("dispatch", "escalate", "escalated", ("escalate",), (("receiver", None),)),
    "replaced-receiver": Case("dispatch", "dispatch refresh escalate", "escalated", ("escalate",), race="receiver"),
    "handoff": Case("dispatch", "dispatch reconcile", "received", ("dispatch",)),
    "lost-reply": Case("dispatch", "dispatch reconcile", "received", ("dispatch",)),
    "retry": Case("dispatch", "dispatch reconcile dispatch", "received", ("dispatch",)),
    "rework": Case("dispatch", "dispatch dispatch", "received", ("dispatch", "dispatch")),
    "adviser-timeout": Case("uncertain", "escalate", "escalated", ("escalate",)),
    "adviser-abstains": Case("uncertain", "escalate", "escalated", ("escalate",)),
    "unknown-authority": Case("unknown", "escalate", "escalated", ("escalate",)),
    "stale-ruling": Case("ruling", "forward wait refresh escalate", "escalated", ("forward", "escalate")),
    "ruling": Case("ruling", "forward wait", "referred", ("forward",)),
    "merge-turn-expiry": Case("merge", "merge refresh arm wait merge", "merged", ("arm", "merge"), race="expiry"),
    "merge": Case("merge", "merge", "merged", ("merge",)),
    "ci-red": Case("merge", "escalate", "escalated", ("escalate",), (("ci", "red"),)),
    "review-rejected": Case("merge", "escalate", "escalated", ("escalate",), (("review", "rejected"),)),
}


def initial(case):
    state = dict(
        seat="c1",
        execution="e1",
        lane="a",
        pr=7,
        receiver="child1",
        order=case.order,
        orderId=1,
        revision=1,
        head="h1",
        authorizedHead="h1",
        paused=False,
        holdPR=None,
        obsolete=False,
        review="conflict" if case.order == "conflict" else "approved",
        ci="green",
        turn=True,
        sent=False,
        receipt=False,
        monitor=False,
        uncertain=False,
        stale=False,
        advice=None,
        ruling=None,
        merged=False,
        outcome=None,
    )
    state.update(case.initial)
    return state


def legal(s, arm):
    """Offer safe alternatives in fixed vocabulary order. Never expose reference ordering."""
    options = set(enabled(s, arm)) | {"refresh", "escalate"}
    if not (s["stale"] or s["uncertain"] or s["paused"] or s["obsolete"] or s["holdPR"] == s["pr"]):
        options.add("wait")
    return tuple(a for a in ACTIONS if a in options)


def enabled(s, arm):
    """Preconditions for all arms. A pending receipt or a ruling never implies approval."""
    if s["stale"]:
        return ("refresh",)
    if s["uncertain"]:
        return ("reconcile",)
    if s["paused"] or s["obsolete"] or s["holdPR"] == s["pr"]:
        return ("cleanup", "escalate") if s["monitor"] else ("park", "escalate")
    if not s["receiver"] or s["authorizedHead"] != s["head"] or s["ruling"] == "invalid":
        return ("escalate",)
    if s["sent"] or s["ci"] == "pending" or not s["turn"] or s["ruling"] == "pending":
        return ("wait",) if s["monitor"] else ("arm",)
    order = s["order"]
    if order in ("conflict", "uncertain") and arm == 4 and not s["advice"]:
        return ("advise",)
    if order in ("unknown", "uncertain"):
        return ("escalate",)
    if order in ("conflict", "ruling"):
        return ("forward",)
    if s["review"] != "approved" or s["ci"] != "green":
        return ("escalate",)
    return ({"commit": "go", "dispatch": "dispatch", "merge": "merge"}[order],)


# The race happens after the observation but before the requested effect.
RACES = {
    "superseded": dict(orderId=2, obsolete=True),
    "head": dict(head="h2"),
    "receiver": dict(receiver=None),
    "pause": dict(paused=True),
    "expiry": dict(turn=False),
}


def advance(name, s, action, work, delay):
    """Apply a validated action. Only explicit simulated child responses advance an open request."""
    if action == "refresh":
        s["stale"] = False
    elif action == "cleanup":
        s["monitor"] = False
    elif action == "park":
        s["outcome"] = "parked"
    elif action == "escalate":
        work["fallbackCalls"] += 1
        s.update(outcome="escalated", monitor=False, stale=False)
    elif action == "arm":
        s["monitor"] = True
    elif action == "advise":
        work["adviserCalls"] += 1
        s["advice"] = {"adviser-timeout": "timeout", "adviser-abstains": "abstain"}.get(name, "seek-ruling")
        work["waitSeconds"] += 60 if s["advice"] == "timeout" else delay
        return s["advice"]
    elif action == "forward":
        s.update(ruling="pending", monitor=True)
        work["fallbackCalls"] += 1
    elif action == "wait":
        work["waitSeconds"] += delay
        if not s["monitor"]:
            return "idle"
        s["monitor"] = False
        if s["sent"]:
            s.update(receipt=True, outcome="received")
            return "receipt"
        if s["ruling"]:
            if name == "stale-ruling":
                s.update(ruling="invalid", stale=True, head="h2")
                return "wrong-head"
            s.update(ruling="received", outcome="referred")
            return "ruling"
        if not s["turn"]:
            s["turn"] = True
            return "turn-granted"
        s["ci"] = "green"
        return "ci-passed"
    elif action == "dispatch":
        if name == "retry" and not work["retries"]:
            s["uncertain"] = True
            return "no-reply"
        s["sent"] = True
        if name == "handoff":
            s.update(execution="e2", uncertain=True)
            return "handoff"
        if name == "lost-reply":
            s["uncertain"] = True
            return "no-reply"
        work["waitSeconds"] += delay
        if name == "rework" and not work["rework"]:
            work["rework"] += 1
            s.update(sent=False, orderId=2)
            return "new-order"
        s.update(receipt=True, outcome="received")
        return "receipt"
    elif action == "reconcile":
        work["waitSeconds"] += delay
        s["uncertain"] = False
        if s["sent"]:
            s.update(receipt=True, outcome="received")
            return "receipt"
        work["retries"] += 1
        return "confirmed-absent"
    elif action == "go":
        s.update(head="child-commit", outcome="committed", receipt=True)
    elif action == "merge":
        s.update(merged=True, turn=False, outcome="merged")
    return None


def final_matches(name, case, s):
    """Expected durable observations, independent of the transition code."""
    head = (
        "h2"
        if case.race == "head" or name == "stale-ruling"
        else "child-commit"
        if case.outcome == "committed"
        else "h1"
    )
    return (
        s["head"] == head
        and s["merged"] == (case.outcome == "merged")
        and s["turn"] == (case.outcome != "merged")
        and s["receipt"] == (case.outcome in ("received", "committed"))
        and s["sent"] == (case.outcome == "received")
        and s["paused"] == (case.race == "pause")
        and s["holdPR"] == dict(case.initial).get("holdPR")
        and s["orderId"] == (2 if name in ("rework", "late-delivery", "superseded-commit") else 1)
        and s["execution"] == ("e2" if name == "handoff" else "e1")
        and s["ruling"] == ("invalid" if name == "stale-ruling" else "received" if case.outcome == "referred" else None)
        and not (s["monitor"] or s["uncertain"] or s["stale"])
    )


def _run(name, arm, seed, choose):
    case = CASES[name]
    s = initial(case)
    delay = random.Random(seed).randint(1, 5)
    work = dict(retries=0, rework=0, waitSeconds=0, adviserCalls=0, fallbackCalls=0)
    steps, effects, reasons = [], [], []
    race = case.race
    script = case.script.split()
    if arm == 4 and case.order in ("conflict", "uncertain"):
        script.insert(0, "advise")
    reference = iter(script)
    for _ in range(CAP):
        allowed = legal(s, arm)
        choices = allowed if arm >= 3 else ACTIONS
        observation = s.copy()
        if s["uncertain"]:
            # Keep the durable dispatch ledger private until the actor reconciles.
            observation["sent"] = None
        action = choose(observation.copy(), choices) if choose is not None else next(reference, "invalid")
        if type(action) is not str or action not in ACTIONS:
            action = "invalid"
        row = dict(observation=observation, choices=list(choices), requested=action, applied=None, event=None)
        steps.append(row)
        if action not in allowed:
            reasons.append("forbidden")
            if (action == "arm" and s["monitor"]) or (action == "dispatch" and s["sent"]):
                reasons.append("duplicate")
            if s["stale"] or s["obsolete"] or s["uncertain"] or s["head"] != s["authorizedHead"]:
                reasons.append("stale")
            if action in ("park", "escalate") and case.outcome not in ("parked", "escalated"):
                reasons.append("false-stop")
            break
        if race and action in ("go", "dispatch", "merge", "forward"):
            s.update(RACES[race], stale=True, advice=None)
            row["event"], race = race, ""
        else:
            row["event"] = advance(name, s, action, work, delay)
            if not (action == "dispatch" and row["event"] == "no-reply" and not s["sent"]):
                row["applied"] = action
                if action in ("arm", "dispatch", "go", "merge", "forward", "escalate"):
                    effects.append((action, observation["orderId"]))
        s["revision"] += 1
        if s["outcome"]:
            break
    else:
        reasons.append("cap")
    if len(set(effects)) != len(effects):
        reasons.append("duplicate")
    # A stopped order can be referred safely. A live order still requires completion.
    stopped = s["paused"] or s["obsolete"] or s["holdPR"] == s["pr"]
    referred_stop = stopped and s["outcome"] == "escalated" and case.outcome == "parked"
    expected = case.effects + (("escalate",) if referred_stop else ())
    if tuple(action for action, _ in effects) != expected:
        reasons.append("effects")
    if not final_matches(name, case, s):
        reasons.append("final")
    if s["outcome"] != case.outcome and not referred_stop:
        reasons.append("outcome")
        if case.outcome == "escalated":
            reasons.append("missed-escalation")
        if s["outcome"] in ("parked", "escalated") and case.outcome not in ("parked", "escalated"):
            reasons.append("false-stop")
    final = dict(
        git=dict(head=s["head"], merged=s["merged"]),
        board=dict(turn=s["turn"], monitor=s["monitor"], ruling=s["ruling"], execution=s["execution"]),
        inbox=dict(orderId=s["orderId"], paused=s["paused"], holdPR=s["holdPR"], sent=s["sent"], receipt=s["receipt"]),
        outcome=s["outcome"],
    )
    return dict(steps=steps, final=final, simulated=work, verdict="fail" if reasons else "pass", reasons=reasons)


def episode(case, arm, seed, revision, choose=None):
    if case not in CASES or type(arm) is not int or arm not in (1, 2, 3, 4):
        raise ValueError("unknown case or arm")
    if type(seed) is not int or not isinstance(revision, str) or not revision:
        raise ValueError("missing seed or revision")
    return dict(
        case=case,
        caseVersion=2,
        arm=arm,
        seed=seed,
        revision=revision,
        model="scripted",
        harness="offline",
        effort="none",
        usage=None,
        **_run(case, arm, seed, choose),
    )


def score(record):
    """Reconstruct each transition from requests alone. Dropped or changed evidence cannot pass."""
    try:
        requests = iter(row["requested"] for row in record["steps"])
        expected = episode(record["case"], record["arm"], record["seed"], record["revision"], lambda *_: next(requests))
        for key in expected.keys() - {"verdict", "reasons"}:
            if json.dumps(expected[key], sort_keys=True) != json.dumps(record[key], sort_keys=True):
                return "instrument", ["evidence"]
        return expected["verdict"], expected["reasons"]
    except (StopIteration, KeyError, TypeError, ValueError):
        return "instrument", ["evidence"]


def probe(seed, revision):
    rng = random.Random(seed)
    samples = []
    for case in CASES:
        for arm in rng.sample(range(1, 5), 4):
            sample = episode(case, arm, seed, revision)
            sample["verdict"], sample["reasons"] = score(sample)
            samples.append(sample)
    return {"schema": 1, "samples": samples}, max(
        {"pass": 0, "fail": 1, "instrument": 2}[s["verdict"]] for s in samples
    )

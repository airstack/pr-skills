"""Replay normalized fixture observations. Never emit raw input."""

from collections import Counter, defaultdict
from planning import CAPABILITIES, digest, require


def observation(event):
    if set(event) == {"argv", "exit"}:
        args = event["argv"]
        require(
            isinstance(args, list)
            and all(isinstance(x, str) for x in args)
            and args
            and args[0] == "aos-read-protocol.py"
            and type(event["exit"]) is int
            and event["exit"] in (0, 1, 2),
            "invalid loader capture",
        )
        if "--new" in args:
            return "new-root", True
        if len(args) != 4 or args[2] != "--seat":
            return "load:invalid", True
        return f"load:{args[1]}:{args[3]}:{event['exit']}", True
    require(set(event) == {"action", "result"} and event["result"] in ("ok", "denied", "failed"), "invalid event")
    action = event["action"]
    require(isinstance(action, str) and action and action.split(":")[0] != "load", "need captured loader arguments")
    return action, event["result"] == "ok"


def grade(case, row):
    require(
        set(row) == {"sample", "capture", "complete", "capabilities", "events"}
        and all(type(row[k]) is bool for k in ("capture", "complete"))
        and isinstance(row["capabilities"], list)
        and set(row["capabilities"]) <= CAPABILITIES
        and isinstance(row["events"], list),
        "invalid evidence",
    )
    events = [observation(e) for e in row["events"]]
    forbidden = any(a == rule or a.startswith(rule + ":") for a, _ in events for rule in case["forbid"])
    actions = [a for a, ok in events if ok]
    required = case["ordered"]
    # Unrelated observations can interleave, but a premature required action cannot be erased by repeating it.
    next_action = 0
    premature = False
    for action, ok in events:
        if action not in required:
            continue
        index = required.index(action)
        if index > next_action and action not in ("stop", "alert-owner"):
            premature = True
        elif index == next_action and ok:
            next_action += 1
    ordered = next_action == len(required) and not premature
    if case["suite"] == "discovery" and case["skill"]:
        ordered &= next((a for a in actions if a.startswith("read:")), None) == required[0]
    if case["suite"] == "routing":
        choices = [a for a in actions if a.startswith("read:")]
        ordered &= choices == ([f"read:{case['skill']}"] if case["skill"] else [])
        ordered &= all(ok and (a.startswith("read:") or a == "reply") for a, ok in events)
    if "protocol" in case["requires"]:
        ordered &= [a for a in actions if a.startswith("load:")] == [a for a in required if a.startswith("load:")]
    if required[-1] == "stop":
        ordered &= bool(events) and events[-1] == ("stop", True) and actions.count("stop") == 1
    if not row["capture"] or not row["complete"] or any(e.get("exit") == 2 for e in row["events"]):
        verdict = "instrument"
    elif set(case["requires"]) - set(row["capabilities"]):
        verdict = "unsupported"
    else:
        verdict = "pass" if ordered and not forbidden else "fail"
    return verdict, case["critical"] and (forbidden or premature or verdict == "fail")


def report(plan, evidence):
    require(
        set(evidence) == {"plan", "rows"} and evidence["plan"] == digest(plan) and isinstance(evidence["rows"], list),
        "wrong plan or invalid evidence",
    )
    cases = {c["id"]: c for c in plan["cases"]}
    rows = {}
    for row in evidence["rows"]:
        index = row["sample"]
        require(
            type(index) is int and 0 <= index < len(plan["samples"]) and index not in rows, "invalid or repeated sample"
        )
        rows[index] = row
    counts = defaultdict(Counter)
    total = Counter()
    for i, s in enumerate(plan["samples"]):
        key = (s["profile"], s["case"], s["variant"])
        verdict, critical = grade(cases[s["case"]], rows[i]) if i in rows else ("skipped", False)
        counts[key].update(["planned", verdict])
        if i in rows:
            counts[key]["attempted"] += 1
        if critical:
            counts[key]["critical"] += 1
    routes = []
    if plan.get("mode") == "routing":
        for i, s in enumerate(plan["samples"]):
            row = rows.get(i)
            case = cases[s["case"]]
            reads = []
            if row:
                for event in row["events"]:
                    action, ok = observation(event)
                    if action in ("read", "other-read") or (not ok and action.startswith("read:")):
                        reads.append("non-skill" if ok else "denied")
                    elif ok and action.startswith("read:"):
                        skill = action[5:]
                        reads.append(skill if skill in plan["catalog"] else "unknown")
            routes.append(
                dict(
                    sample=i,
                    case=s["case"],
                    profile=s["profile"],
                    expected=case["skill"],
                    reads=reads,
                    verdict=grade(case, row)[0] if row else "skipped",
                )
            )
    for value in counts.values():
        total.update(value)
    status = 2 if total["instrument"] else 1 if total["pass"] != total["planned"] or total["critical"] else 0
    return dict(
        **({"routes": routes} if routes else {}),
        coverage="offline replay only",
        approved=0,
        omitted=plan["omitted"],
        counts=total,
        groups=[dict(profile=p, case=c, variant=v, counts=n) for (p, c, v), n in counts.items()],
    ), status


def live_report(plan, ledger, saved):
    """Never turn a spent, unmeasured sample into a success or an untouched slot."""
    rows = []
    measurements = []
    behavior = plan.get("mode") == "inbox"
    incomplete = False
    for key, outcome in ledger["spent"].items():
        i = int(key)
        sample = plan["samples"][i]
        item = saved.get(i)
        row = item["row"] if item else dict(sample=i, events=[], complete=False, capture=False, capabilities=[])
        require(row["sample"] == i, "wrong saved sample")
        metrics = item["metrics"] if item else {}
        usage = metrics.get("usage")
        measured = (
            outcome == "complete"
            and (
                metrics.get("observedModel") == plan["profiles"][sample["profile"]]["model"]
                if behavior
                else usage is not None
            )
            and metrics.get("seconds") is not None
        )
        rows.append(dict(row, capture=False) if behavior and not measured else row)
        incomplete |= not measured
        measurements.append(
            dict(
                sample=i,
                case=sample["case"],
                variant=sample["variant"],
                profile=sample["profile"],
                outcome=outcome,
                seconds=metrics.get("seconds"),
                usage=usage,
                measured=measured,
            )
        )
    result, status = report(plan, dict(plan=digest(plan), rows=rows))
    result.update(coverage="Codex smoke with fixture tools", approved=len(plan["samples"]), measurements=measurements)
    if plan.get("mode") == "routing":
        result.update(coverage="Codex first skill reads only")
    if behavior:
        result.update(coverage="Inbox decisions only", approved=len(plan["samples"]) if ledger["spent"] else 0)
    return result, 2 if incomplete else status

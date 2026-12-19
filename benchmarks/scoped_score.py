"""Score supplied trial observations against the frozen manifest.

Nothing here runs a model or touches a forge. An observation is one JSON file
per workload, triple and arm. A missing or null measurement is unknown, and
unknown can never pass a threshold.
"""

import json
import math
import re
import statistics
from pathlib import Path

from benchmarks import scoped_prompts as prompts
from benchmarks import scoped_qualification as qualification

TAG = re.compile(r"^v\d+\.\d+\.\d+(-rc\.\d+)?$")
CALLS = ("workflow", "watch", "report", "native", "harness")
PAIRS = (("aos", "ordinary"), ("report", "ordinary"), ("aos", "report"))
OPS = {
    "lt": lambda a, b: a < b,
    "le": lambda a, b: a <= b,
    "ge": lambda a, b: a >= b,
    "eq": lambda a, b: a == b,
}
STRICT = {"lt": "lt", "le": "lt", "ge": "gt"}


def num(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return value if ok and not math.isnan(value) and value >= 0 else None


def get(obj, path):
    for part in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
    return obj


def known_sum(values):
    values = list(values)
    return None if not values or None in values else sum(values)


def metric(obs, name):
    """Return a number or None. None means unknown."""
    parts = obs.get("participants") or []
    elapsed = num(obs.get("elapsed_s"))
    resolved = num(get(obs, "counts.resolved_issues"))
    if name == "total_tokens":
        return known_sum(num(p.get("tokens")) for p in parts)
    if name == "total_cost_usd":
        return known_sum(num(p.get("cost_usd")) for p in parts)
    if name == "total_calls":
        calls = obs.get("calls") or {}
        return known_sum(num(calls.get(k)) for k in CALLS)
    if name == "resolved_per_hour":
        if resolved is None or not elapsed:
            return None
        return resolved / (elapsed / 3600)
    if name == "cost_per_resolution":
        cost = metric(obs, "total_cost_usd")
        if cost is None or resolved is None:
            return None
        return cost / resolved if resolved else math.inf
    if name == "monitoring_per_hour":
        requests = num(obs.get("monitoring_requests"))
        if requests is None or not elapsed:
            return None
        return requests / (elapsed / 3600)
    return num(get(obs, name))


def evidence_state(obs, workload):
    """True when every required flag is true, False on any false, else None."""
    flags = [get(obs, "evidence." + f) for f in workload["evidence"]]
    if any(i["id"] == "delayed_dispatch" for i in workload["injections"]):
        flags.append(qualification.dispatch_result(obs, workload))
    if False in flags:
        return False
    return True if all(f is True for f in flags) else None


def trial_ok(obs, workload):
    """Required evidence present and nothing missed or stranded."""
    state = evidence_state(obs, workload)
    missed = metric(obs, "missed_obligations")
    left = metric(obs, "counts.unfinished_at_cutoff")
    if state is False or missed or (left and workload["kind"] != "scale"):
        return False
    known = missed is not None and (left is not None or workload["kind"] == "scale")
    return True if state and known else None


def validate(obs, manifest, workload, trial):
    problems = []
    if obs.get("schema") != 1:
        problems.append("schema is not 1")
    if obs.get("manifest") != manifest["digest"]:
        problems.append("manifest digest differs")
    arm = obs.get("arm")
    if arm not in trial["arms"]:
        return problems + ["arm is not planned for this trial"]
    space = obs.get("workspace") or {}
    if space.get("base_digest") != manifest["fixture"]["base_digest"]:
        problems.append("base tree differs or is unknown")
    if space.get("problems") != []:
        problems.append("workspace check missing or not clean")
    if not manifest["arms"][arm]["skills"]:
        seen = space.get("skills_visible")
        if not isinstance(seen, list):
            problems.append("visible skills unknown")
        elif any(str(s).startswith(("pr-", "aos")) for s in seen):
            problems.append("a pr skill was visible to a no-skills arm")
        if metric(obs, "effort.aos_violations") != 0:
            problems.append("aos or skill use unknown or nonzero in a restricted arm")
    if manifest["arms"][arm]["runtime"]:
        cand = obs.get("candidate") or {}
        if not TAG.match(str(cand.get("tag"))):
            problems.append("candidate tag is not a released tag")
        for key in ("commit", "runtime_sha256", "policy"):
            if not cand.get(key):
                problems.append(f"candidate {key} unknown")
    parts = obs.get("participants") or []
    top = prompts.top_role(workload)
    done = obs.get("injections") or {}
    v2 = manifest.get("qualification_version") == 2
    if qualification.directed(manifest, workload):
        problems.extend(qualification.scheduling_problems(obs))
    roles = {p.get("role") for p in parts}
    missing = set(trial["assignments"]) - roles
    skipped = {i["id"] for i in workload["injections"] if done.get(i["id"]) is not True}
    cutoff = v2 and qualification.documented_cutoff(obs, workload, missing, skipped)
    if v2:
        if roles - set(trial["assignments"]):
            problems.append("unexpected participant role")
        if (
            obs.get("unreachable_roles") or obs.get("unreachable_injections")
        ) and not cutoff:
            problems.append("unverified cutoff or mismatched absences")
    for role, assign in trial["assignments"].items():
        mine = [p for p in parts if p.get("role") == role]
        if not mine and not cutoff:
            problems.append(f"no {role} participant recorded")
        for p in mine:
            if p.get("model") not in (assign["alias"], assign["model"]):
                problems.append(f"{role} model differs from the assignment")
            if p.get("effort") != assign["effort"]:
                problems.append(f"{role} effort differs from the assignment")
    want = prompts.prompt_digest(prompts.expand(manifest, workload, trial, arm, top))
    if not any(p.get("role") == top and p.get("prompt_sha256") == want for p in parts):
        problems.append(f"{top} prompt digest differs or is unknown")
    for inj in workload["injections"]:
        if inj["id"] == "delayed_dispatch" and not (cutoff and inj["id"] in skipped):
            outcome = qualification.dispatch_result(obs, workload)
            if outcome is False:
                continue  # A bypass is a failed outcome, not an invalid setup.
            if outcome is None:
                problems.append("missing dispatch evidence")
        if not cutoff and done.get(inj["id"]) is not True:
            problems.append(f"injection {inj['id']} not applied")
    return problems


def load(path):
    """Read every observation file under a directory."""
    found = []
    for file in sorted(Path(path).rglob("*.json")):
        try:
            data = json.loads(file.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and "arm" in data and "workload" in data:
            data["_file"] = str(file)
            found.append(data)
    return found


def series_of(found):
    return sorted({str(o.get("series")) for o in found})


def collect(manifest, found, series):
    """Split observations into usable ones, invalid ones and history."""
    usable, invalid, history = {}, [], []
    groups = {}
    for obs in found:
        if str(obs.get("series")) != series:
            continue
        key = (obs.get("workload"), obs.get("triple"), obs.get("arm"))
        groups.setdefault(key, []).append(obs)
    for (name, triple, arm), items in sorted(groups.items(), key=str):
        counted = [o for o in items if not o.get("void_reason")]
        history += [
            {
                "trial": f"{name}-{triple}",
                "arm": arm,
                "file": o["_file"],
                "void_reason": o["void_reason"],
            }
            for o in items
            if o.get("void_reason")
        ]
        try:
            workload, trial = prompts.find(manifest, name, triple)
        except KeyError:
            invalid.append(
                {
                    "trial": f"{name}-{triple}",
                    "arm": arm,
                    "problems": ["trial is not in the manifest"],
                }
            )
            continue
        if manifest.get("qualification_version") == 2:
            for item in items:
                reason = item.get("void_reason")
                if reason and (
                    not isinstance(reason, str)
                    or not reason.strip()
                    or not validate(item, manifest, workload, trial)
                ):
                    invalid.append(
                        {
                            "trial": trial["id"],
                            "arm": arm,
                            "problems": [
                                "void requires an invalid setup or measurement and a written reason"
                            ],
                        }
                    )
        if len(counted) != 1:
            if counted:
                invalid.append(
                    {
                        "trial": trial["id"],
                        "arm": arm,
                        "problems": ["several attempts without a void reason"],
                    }
                )
            continue
        problems = validate(counted[0], manifest, workload, trial)
        if problems:
            invalid.append({"trial": trial["id"], "arm": arm, "problems": problems})
        else:
            usable[(name, triple, arm)] = counted[0]
    return usable, invalid, history


def budget_rows(workload, usable):
    """Check each absolute limit on every usable observation of its arms."""
    rows, state = [], "pass"
    for trial in workload["trials"]:
        for arm in trial["arms"]:
            obs = usable.get((workload["name"], trial["triple"], arm))
            if obs is None:
                state = "unknown" if state == "pass" else state
                continue
            for rule in workload["budgets"]:
                if arm not in rule["arms"]:
                    continue
                value = metric(obs, rule["metric"])
                ok = None if value is None else OPS[rule["op"]](value, rule["limit"])
                rows.append(
                    {
                        "trial": trial["id"],
                        "arm": arm,
                        "metric": rule["metric"],
                        "op": rule["op"],
                        "limit": rule["limit"],
                        "value": value,
                        "result": _word(ok),
                    }
                )
                if ok is False:
                    state = "fail"
                elif ok is None and state == "pass":
                    state = "unknown"
    return state, rows


def _word(flag):
    return {True: "pass", False: "fail", None: "unknown"}[flag]


def extract(rule, workload, a, b):
    """Return a (value_a, value_b) pair, or None when either is unknown."""
    if a is None or b is None:
        return None
    kind = rule["kind"]
    if kind in ("median", "sum"):
        va, vb = metric(a, rule["metric"]), metric(b, rule["metric"])
        return None if va is None or vb is None else (va, vb)
    if kind == "loss":
        sa, sb = evidence_state(a, workload), evidence_state(b, workload)
        unknown = (sa is None and sb is not False) or (sa is False and sb is None)
        return None if unknown else (sa, sb)
    if kind == "reliability":
        ra, rb = trial_ok(a, workload), trial_ok(b, workload)
        return None if ra is None or rb is None else (ra, rb)
    raise ValueError(kind)


def judge(rule, pairs):
    """Return (passed, strictly_better) for the known pairs of one rule."""
    kind = rule["kind"]
    if kind in ("median", "sum"):
        agg = statistics.median if kind == "median" else sum
        a, b = agg(p[0] for p in pairs), agg(p[1] for p in pairs)
        op = rule["op"]
        mode = STRICT[op]
        return OPS[op](a, b), (a < b if mode == "lt" else a > b), (a, b)
    if kind == "loss":
        lost = sum(1 for sa, sb in pairs if sb is True and sa is False)
        return lost == 0, False, (lost, 0)
    a, b = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
    return a >= b, a > b, (a, b)


def compare(workload, usable, left, right):
    """Evaluate every rule of a workload for one pair of arms."""
    total = len(workload["trials"])
    results, done = [], {}
    for rule in workload["rules"]:
        if rule["kind"] == "strict_any":
            flags = [done[i] for i in rule["of"]]
            if any(f["strict"] for f in flags):
                result, hint = "pass", "pass"
            elif any(f["result"] == "unknown" for f in flags):
                result, hint = "unknown", None
            else:
                result, hint = "fail", "fail"
            row = {"id": rule["id"], "result": result, "indicative": hint}
        else:
            pairs = [
                extract(
                    rule,
                    workload,
                    usable.get((workload["name"], t["triple"], left)),
                    usable.get((workload["name"], t["triple"], right)),
                )
                for t in workload["trials"]
            ]
            known = [p for p in pairs if p is not None]
            row = {
                "id": rule["id"],
                "n": len(known),
                "of": total,
                "result": "unknown",
                "indicative": None,
                "strict": False,
            }
            if known:
                passed, strict, shown = judge(rule, known)
                row["indicative"] = _word(passed)
                row["strict"] = strict
                row["values"] = [_clean(x) for x in shown]
                if len(known) == total:
                    row["result"] = _word(passed)
        done[rule["id"]] = row
        results.append(row)
    states = {r["result"] for r in results}
    verdict = (
        "fail" if "fail" in states else "unknown" if "unknown" in states else "pass"
    )
    return {"verdict": verdict, "rules": results}


def _clean(value):
    if isinstance(value, float):
        return "inf" if math.isinf(value) else round(value, 4)
    return value


def recommend(pairs):
    """Prefer report-only where full AOS adds no measurable benefit."""
    ao, ro, ar = (
        pairs[k]["verdict"] for k in ("aos-ordinary", "report-ordinary", "aos-report")
    )
    if "unknown" in (ao, ro, ar):
        return "undetermined"
    if ao == "pass" and (ar == "pass" or ro != "pass"):
        return "aos"
    return "report-only" if ro == "pass" else "ordinary"


def smoke(workload, usable):
    obs = usable.get(("smoke", 1, "aos"))
    if obs is None:
        return {"gate": "incomplete", "checks": []}
    _, rows = budget_rows(workload, usable)
    ok = trial_ok(obs, workload)
    checks = [{"check": "evidence and nothing missed", "result": _word(ok)}]
    tokens = metric(obs, "total_tokens")
    checks.append(
        {
            "check": "participant token counts available",
            "result": _word(
                None
                if tokens is None or not obs.get("participants")
                else all(p["tokens"] > 0 for p in obs["participants"])
            ),
        }
    )
    checks += [
        {"check": f"{r['metric']} {r['op']} {r['limit']}", "result": r["result"]}
        for r in rows
    ]
    results = {c["result"] for c in checks}
    gate = (
        "stop" if "fail" in results else "incomplete" if "unknown" in results else "go"
    )
    return {"gate": gate, "checks": checks}


def series_problems(usable):
    seen = {
        tuple(
            (o.get("candidate") or {}).get(k)
            for k in ("tag", "commit", "runtime_sha256", "policy")
        )
        for (_, _, arm), o in usable.items()
        if arm != "ordinary"
    }
    return ["candidate or policy changed inside the series"] if len(seen) > 1 else []


def score(manifest, found, series):
    usable, invalid, history = collect(manifest, found, series)
    out = {
        "manifest": manifest["digest"],
        "series": series,
        "workloads": {},
        "invalid": invalid,
        "history": history,
        "problems": series_problems(usable),
    }
    v2 = manifest.get("qualification_version") == 2
    verdicts = []
    for workload in manifest["workloads"]:
        name = workload["name"]
        checks = []
        if v2:
            for trial in workload["trials"]:
                for arm in trial["arms"]:
                    obs = usable.get((name, trial["triple"], arm))
                    if obs is None:
                        continue
                    if qualification.directed(manifest, workload):
                        count = obs.get("scheduling_turns")
                        admin = metric(obs, "effort.admin_turns")
                        known = (
                            count is not None
                            and obs.get("scheduling_evidence") is not None
                            and admin is not None
                            and all(
                                p.get("turns") is not None for p in obs["participants"]
                            )
                        )
                        checks.append(
                            {
                                "trial": trial["id"],
                                "arm": arm,
                                "check": "scheduling",
                                "scheduling_turns": count,
                                "admin_turns": admin,
                                "result": "pass" if known else "unknown",
                            }
                        )
                    if arm == "aos":
                        checks.extend(
                            qualification.checks(manifest, workload, trial, obs, metric)
                        )
                    else:
                        known = trial_ok(obs, workload) is not None and all(
                            metric(obs, key) is not None
                            for key in (
                                "counts.unfinished_at_cutoff",
                                "counts.merged_prs",
                                "counts.resolved_issues",
                                "missed_obligations",
                            )
                        )
                        checks.append(
                            {
                                "trial": trial["id"],
                                "arm": arm,
                                "check": "control outcome recorded",
                                "result": "pass" if known else "unknown",
                            }
                        )
        if workload["kind"] == "gate":
            row = smoke(workload, usable)
            if v2:
                row["checks"].extend(checks)
                results = {check["result"] for check in checks}
                if "fail" in results:
                    row["gate"] = "stop"
                elif "unknown" in results and row["gate"] == "go":
                    row["gate"] = "incomplete"
            out["workloads"][name] = row
            verdicts.append({"go": "pass", "stop": "fail"}.get(row["gate"], "unknown"))
            continue
        state, rows = budget_rows(workload, usable)
        pairs = {f"{a}-{b}": compare(workload, usable, a, b) for a, b in PAIRS}
        main = pairs["aos-ordinary"]["verdict"]
        if v2:
            results = {check["result"] for check in checks}
            main = (
                "fail"
                if "fail" in results
                else "unknown"
                if "unknown" in results
                else "pass"
            )
        verdict = (
            "fail"
            if "fail" in (main, state)
            else "unknown"
            if "unknown" in (main, state)
            else "pass"
        )
        out["workloads"][name] = {
            **({"checks": checks} if v2 else {}),
            "verdict": verdict,
            "budgets": state,
            "pairs": pairs,
            "recommendation": recommend(pairs),
            "budget_rows": [r for r in rows if r["result"] != "pass"],
        }
        verdicts.append(verdict)
    bad = "fail" if out["problems"] else None
    out["verdict"] = bad or (
        "fail"
        if "fail" in verdicts
        else "pass"
        if all(v == "pass" for v in verdicts)
        else "incomplete"
    )
    if v2 and invalid and out["verdict"] == "pass":
        out["verdict"] = "incomplete"
    out["next"] = next_step(manifest, out, usable)
    return out


def next_step(manifest, result, usable):
    """Pick the cheapest useful next action. Simple trials come first."""
    if manifest.get("qualification_version") == 2:
        if result["problems"]:
            return {"action": "stop", "why": result["problems"][0]}
        for name, row in result["workloads"].items():
            if row.get("verdict") == "fail" or row.get("gate") == "stop":
                return {
                    "action": "stop",
                    "workload": name,
                    "why": "Qualification failed. Fix and start a new series.",
                }
        if result["invalid"]:
            return {
                "action": "review",
                "why": "Inspect invalid observations before any rerun.",
            }
        for name, row in result["workloads"].items():
            if any(
                c["result"] == "unknown"
                for c in row["checks"] + row.get("budget_rows", [])
            ):
                return {
                    "action": "fill",
                    "workload": name,
                    "why": "Supply missing qualification evidence.",
                }
    for workload in sorted(manifest["workloads"], key=lambda w: w["stage"]):
        row = result["workloads"][workload["name"]]
        if row.get("verdict", row.get("gate")) in ("pass", "go"):
            continue
        if row.get("verdict") == "fail" or row.get("gate") == "stop":
            return {
                "action": "stop",
                "workload": workload["name"],
                "why": "A threshold failed. Fix upstream, review, tag and start a new series.",
            }
        for trial in workload["trials"]:
            for arm in trial["arms"]:
                if (workload["name"], trial["triple"], arm) not in usable:
                    return {
                        "action": "run",
                        "trial": trial["id"],
                        "arm": arm,
                        "why": "no usable observation",
                    }
        return {
            "action": "fill",
            "workload": workload["name"],
            "why": "all trials are in. Fill the unknown measurements.",
        }
    return {
        "action": "done",
        "why": "every workload passed. Publish aggregate evidence.",
    }

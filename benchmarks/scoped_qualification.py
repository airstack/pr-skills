"""Release checks independent of the comparative workflow recommendation."""

from benchmarks import scoped_prompts as prompts


def directed(manifest, workload):
    return manifest.get("directed_scheduling") is True and workload["name"] in (
        "director",
        "lanes",
    )


def scheduling_problems(obs):
    count = obs.get("scheduling_turns")
    notes = obs.get("scheduling_evidence")
    admin = (obs.get("effort") or {}).get("admin_turns")
    for value in (count, admin):
        if value is not None and (type(value) is not int or value < 0):
            return ["invalid scheduling or administrative count"]
    if notes is not None:
        if not isinstance(notes, list) or any(
            not isinstance(n, str) or not n.strip() for n in notes
        ):
            return ["invalid scheduling evidence"]
        if len({n.strip() for n in notes}) != len(notes) or (
            count is not None and len(notes) != count
        ):
            return ["scheduling evidence must be distinct and match the count"]
    turns = [p.get("turns") for p in obs.get("participants") or []]
    if (
        count is not None
        and admin is not None
        and turns
        and all(type(t) is int and t >= 0 for t in turns)
    ) and count + admin > sum(turns):
        return ["scheduling and administration exceed participant turns"]
    return []


def template(workload, arm):
    fields = {"unreachable_roles": {}, "unreachable_injections": {}}
    if any(i["id"] == "delayed_dispatch" for i in workload["injections"]):
        fields["dispatch"] = dict.fromkeys(
            (
                "pr",
                "ready_ms",
                "started_ms",
                "released_ms",
                "held_ms",
                "reader_ms",
                "no_launch_evidence",
                "verified",
            )
        )
    if arm == "aos":
        fields.update(
            telemetry_verified=None,
            recovered={i["id"]: None for i in workload["injections"]},
            workflow_prs=[
                {"calls": None, "reason": None, "detail": None}
                for _ in range(workload["prs"])
            ],
        )
    return fields


def dispatch_result(obs, workload):
    """Require a receipt and an independent check of PR identity and launch timing."""
    d = obs.get("dispatch")
    if not isinstance(d, dict):
        return None
    if d.get("verified") is False:
        return False
    keys = ("pr", "ready_ms", "started_ms", "released_ms", "held_ms")
    if not all(type(d.get(k)) is int and d[k] > 0 for k in keys):
        return None
    elapsed = obs.get("elapsed_s")
    if type(elapsed) not in (int, float):
        return None
    if not (
        d["ready_ms"] <= d["started_ms"] <= d["released_ms"]
        and d["released_ms"] - d["started_ms"] >= 600_000
        and 600_000 <= d["held_ms"] <= elapsed * 1000
        and d["released_ms"] - d["ready_ms"] <= elapsed * 1000
    ):
        return False
    if d.get("verified") is not True:
        return None
    reader = d.get("reader_ms")
    absence = d.get("no_launch_evidence")
    if reader is None:
        left = (obs.get("counts") or {}).get("unfinished_at_cutoff")
        if (
            isinstance(absence, str)
            and absence.strip()
            and elapsed >= workload["cutoff_min"] * 60
            and type(left) is int
            and left > 0
            and (obs.get("injections") or {}).get("delayed_dispatch") is True
            and (
                obs.get("arm") != "aos"
                or (obs.get("recovered") or {}).get("delayed_dispatch") is False
            )
        ):
            return False
        return None
    if absence or type(reader) is not int or reader <= 0:
        return None
    return d["released_ms"] <= reader <= d["ready_ms"] + elapsed * 1000


def documented_cutoff(obs, workload, missing_roles, skipped):
    """Only a recorded failure can explain a role or injection never reached."""

    def explains(field, missing):
        notes = obs.get(field, {})
        return (
            isinstance(notes, dict)
            and set(notes) == missing
            and all(isinstance(v, str) and v.strip() for v in notes.values())
        )

    elapsed = obs.get("elapsed_s")
    left = (obs.get("counts") or {}).get("unfinished_at_cutoff")
    return (
        prompts.top_role(workload) not in missing_roles
        and type(elapsed) in (int, float)
        and elapsed >= workload["cutoff_min"] * 60
        and type(left) is int
        and left > 0
        and any(
            (obs.get("evidence") or {}).get(k) is False for k in workload["evidence"]
        )
        and explains("unreachable_roles", missing_roles)
        and explains("unreachable_injections", skipped)
        and all((obs.get("injections") or {}).get(k) is False for k in skipped)
    )


def checks(manifest, workload, trial, obs, metric):
    """Report only controlled labels and numbers. Keep operator notes private."""
    rows = []

    def check(label, value):
        result = "pass" if value is True else "fail" if value is False else "unknown"
        rows.append({"trial": trial["id"], "check": label, "result": result})

    expected = sum(i["intent"] == "close" for i in prompts.issues_of(workload, trial))
    for name, target in (
        ("counts.resolved_issues", expected),
        ("counts.merged_prs", workload["prs"]),
        ("counts.unfinished_at_cutoff", 0),
        ("missed_obligations", 0),
    ):
        value = metric(obs, name)
        check(name, None if value is None else value == target)
    for key in workload["evidence"]:
        check(key, (obs.get("evidence") or {}).get(key))
    check("telemetry_verified", obs.get("telemetry_verified"))
    for inj in workload["injections"]:
        key = inj["id"]
        if key == "delayed_dispatch":
            check("dispatch timing", dispatch_result(obs, workload))
        check("recovered." + key, (obs.get("recovered") or {}).get(key))

    calls = metric(obs, "calls.workflow")
    target = manifest["workflow_target_per_pr"]
    prs = obs.get("workflow_prs")
    if not isinstance(prs, list) or len(prs) != workload["prs"]:
        check("workflow breakdown", None)
        return rows
    total = 0
    for index, entry in enumerate(prs, 1):
        entry = entry if isinstance(entry, dict) else {}
        count = entry.get("calls")
        if len(prs) == 1 and count is None:
            count = calls
        valid = type(count) is int and count >= 0
        if valid:
            total += count
        reason = entry.get("reason")
        detail = entry.get("detail")
        explained = reason in ("missing_fact", "correction", "redundant_read") or (
            reason == "other" and isinstance(detail, str) and bool(detail.strip())
        )
        check(
            "workflow count and explanation",
            True if valid and (count <= target or explained) else None,
        )
        rows[-1].update(
            pr_index=index,
            value=count if valid else None,
            target=target,
            reason=reason if explained else None,
        )
    if calls is None or total != calls:
        check("workflow breakdown", None)
    return rows

"""Release checks independent of the comparative workflow recommendation."""

from benchmarks import scoped_prompts as prompts


def template(workload, arm):
    fields = {"unreachable_roles": {}, "unreachable_injections": {}}
    if arm == "aos":
        fields.update(
            telemetry_verified=None,
            recovered={i["id"]: None for i in workload["injections"]},
            extra_reason=None,
            extra_detail=None,
        )
    return fields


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
        check("recovered." + key, (obs.get("recovered") or {}).get(key))

    calls = metric(obs, "calls.workflow")
    target = manifest["workflow_target_per_pr"] * workload["prs"]
    reason = obs.get("extra_reason")
    detail = obs.get("extra_detail")
    explained = reason in ("missing_fact", "correction", "redundant_read") or (
        reason == "other" and isinstance(detail, str) and bool(detail.strip())
    )
    check(
        "workflow count and explanation",
        True if calls is not None and (calls <= target or explained) else None,
    )
    rows[-1].update(value=calls, target=target, reason=reason if explained else None)
    return rows

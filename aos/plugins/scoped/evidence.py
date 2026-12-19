"""Read one PR snapshot, reducing test claims independently of provider access."""

import os
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime

import click

from aos.forge import ForgeError
from aos.observe import trace

from . import rules
from .context import forge
from .runtime import action
from .test_provider import CONTEXT, SHA, latest, publish, stamp, tags

__all__ = ["ACTIONS", "publish", "summary"]

_ORDER = ("failed", "pending", "unknown", "missing", "skipped", "passed")
_ALIASES = {"timed_out": "failed", "cancelled": "unknown", "neutral": "skipped"}


def _state(states, gaps):
    values = set(states)
    if gaps:
        values.add("unknown")
    return next((state for state in _ORDER if state in values), "missing")


def _latest(rows):
    """Run start determines run order. Attempt number decides within a run."""
    keys = latest(rows)
    selected = [row for row in rows if (row["run"], row["attempt"]) in keys]
    if len(keys) != 1:
        for row in selected:
            row.update(state="unknown", reason="ambiguous run order")
        return
    finals = {r["result"] for r in selected if r["result"] != "pending"}
    for row in selected:
        if finals and row["result"] == "pending":
            continue
        if len(finals) > 1:
            row.update(state="unknown", reason="conflicting terminal results")
        else:
            row["state"] = _ALIASES.get(row["result"], row["result"])
            row.pop("reason")


def _reports(
    pr,
    comments,
    rows,
    gaps,
    *,
    source,
    suite,
    head,
    candidate,
    environment,
    inputs,
    definition,
):
    groups = defaultdict(list)
    seen = set()
    match = {
        "repo": pr.repository.name,
        "pr": str(pr.number),
        "provider": source,
        "suite": suite,
    }
    for comment in comments:
        for record, valid in tags(comment.body):
            if any(
                value is not None and key in record and str(record[key]) != value
                for key, value in match.items()
            ):
                continue
            if not valid:
                if record.get("suite", "").isprintable() and record.get("suite"):
                    rows[record["suite"]].append(
                        {
                            "state": "unknown",
                            "reason": "Malformed test report",
                            "url": comment.url,
                        }
                    )
                else:
                    gaps.append(f"Malformed test report {comment.url}")
                continue
            key = (comment.author, tuple(sorted(record.items())))
            if key in seen:
                continue
            seen.add(key)
            row = dict(
                record,
                author=comment.author,
                url=comment.url,
                updated=comment.updated,
                state="missing",
                reason="superseded",
            )
            rows[row["suite"]].append(row)
            if row["head"] != head or head != pr.head:
                row["reason"] = "head moved"
            elif row.get("base", pr.base) != pr.base:
                row["reason"] = "target moved"
            elif row["suite"] == "integration" and "base" not in row:
                row["reason"] = "integration base unverified"
            elif candidate != row.get("candidate") or (not candidate and "base" in row):
                row["reason"] = "candidate mismatch or unverified"
            elif any(
                value is not None and row.get(k) != value
                for k, value in (
                    ("environment", environment),
                    ("inputs", inputs),
                    ("definition", definition),
                )
            ):
                row["reason"] = "test inputs differ"
            else:
                groups[tuple(row.get(k) for k in ("provider", *CONTEXT))].append(row)
    for group in groups.values():
        _latest(group)


def _caller(observation):
    try:
        run, attempt, job = (
            int(os.environ[key])
            for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB_ID")
        )
    except (KeyError, ValueError):
        return None
    return observation.find(run_id=run, attempt=attempt, job_id=job)


def _hosted(api, pr, rows, gaps, requirement_gaps, suite, head, hosted):
    try:
        observation = (
            hosted.result()
            if hosted is not None
            else rules.observe(api, head, pr.target)
        )
    except ForgeError:
        gaps.append("Hosted checks unavailable")
        return None, False
    # Branch rules affect completeness, never the results of observed suites.
    for gap in observation.coverage.gaps:
        if gap.source != "required":
            gaps.append(f"{gap.source} {gap.reason}")
        elif gap.reason == "plan_unavailable":
            requirement_gaps.append(
                "Required checks unavailable on current GitHub plan"
            )
        else:
            requirement_gaps.append(f"required {gap.reason}")
    if not observation.expected.known and not any(
        g.source == "required" and g.reason == "plan_unavailable"
        for g in observation.coverage.gaps
    ):
        requirement_gaps.insert(0, "Required checks unknown")
    if not observation.coverage.complete and not observation.coverage.gaps:
        gaps.append("Hosted checks incomplete")
    caller = _caller(observation)
    for check in observation.checks:
        if check == caller or suite is not None and suite != check.name:
            continue
        row = dict(
            asdict(check), provider="hosted", suite=check.name, result=check.state
        )
        if head != pr.head:
            row.update(state="missing", reason="head moved")
        rows[check.name].append(row)
    for req in observation.missing():
        if suite is None or suite == req.context:
            rows[req.context].append(
                dict(
                    asdict(req),
                    provider="hosted",
                    suite=req.context,
                    required=True,
                    state="missing",
                    reason="required · not reported",
                )
            )
    return (asdict(caller) if caller else None), observation.expected.known


def _observations(suites):
    """Separate current results from coverage gaps and stale report history."""
    observed = {}
    details = []
    for suite in suites:
        name = suite["suite"]
        sources = defaultdict(list)
        missing_required = malformed = False
        for row in suite["rows"]:
            if row["state"] == "missing":
                if row.get("required") and "result" not in row:
                    missing_required = True
            elif "provider" in row:
                sources[row["provider"]].append(row["state"])
            else:
                malformed = True
        for provider, states in sorted(sources.items()):
            state = _state(states, ())
            observed.setdefault(provider, {})[name] = state
            details.append(f"{provider} {name} {state}")
        if missing_required:
            details.append(f"required {name} missing")
        if malformed:
            details.append(f"{name} malformed test report")
        elif not sources and not missing_required:
            details.append(f"{name} {suite['state']}")
    return observed, details


def summary(
    api,
    pr,
    comments,
    *,
    complete=True,
    source=None,
    suite=None,
    head=None,
    candidate=None,
    environment=None,
    inputs=None,
    definition=None,
    hosted=None,
):
    head = head or pr.head
    gaps = []
    requirement_gaps = []
    rows = defaultdict(list)
    if suite is not None:
        rows[suite] = []
    if source != "hosted":
        if not complete:
            gaps.append("Comments incomplete")
        _reports(
            pr,
            comments,
            rows,
            gaps,
            source=source,
            suite=suite,
            head=head,
            candidate=candidate,
            environment=environment,
            inputs=inputs,
            definition=definition,
        )
    caller, required_known = (
        _hosted(api, pr, rows, gaps, requirement_gaps, suite, head, hosted)
        if source in (None, "hosted")
        else (None, None)
    )
    suites = []
    for name, items in sorted(rows.items()):
        for row in items:
            started = row.get("started") or row.get("started_at")
            if row["state"] == "pending" and started:
                try:
                    row["age_seconds"] = max(
                        0, int((datetime.now(UTC) - stamp(started)).total_seconds())
                    )
                except ValueError:
                    gaps.append("Invalid start time")
        states = [
            r["state"]
            for r in items
            if r["state"] != "missing"
            or (r.get("provider") == "hosted" and r.get("required"))
        ]
        suites.append({"suite": name, "state": _state(states, gaps), "rows": items})
    gaps.extend(requirement_gaps)
    state = _state([s["state"] for s in suites], gaps)
    trace.event("evidence.state", result=state, count=len(suites), pending=bool(gaps))
    observed, details = _observations(suites)
    detail = " · ".join([*details, *gaps])
    return {
        "version": 2,
        "head": head,
        "current_head": pr.head,
        "state": state,
        "detail": detail or "No matching tests",
        "observed_tests": observed,
        "required_checks_known": required_known,
        "suites": suites,
        "gaps": gaps,
        "caller": caller,
    }


@action("pr.tests", write=False)
@click.argument("number", type=click.IntRange(min=1))
@click.option("--source", help="Only hosted checks or one provider ID.")
@click.option("--suite")
@click.option("--head")
@click.option("--candidate")
@click.option("--environment")
@click.option("--inputs")
@click.option("--definition")
def tests(number, **filters):
    """Inspect hosted checks and published reports without running tests."""
    for key in ("head", "candidate"):
        if filters[key] is not None and not SHA.fullmatch(filters[key]):
            raise click.BadParameter(
                "expected a full lowercase SHA", param_hint="--" + key
            )
    api = forge()
    pr = api.pull(number)
    comments, complete = (), True
    if filters["source"] != "hosted":
        try:
            found = api.comments(number)
            comments, complete = found.items, found.complete
        except ForgeError:
            complete = False
    return summary(api, pr, comments, complete=complete, **filters)


ACTIONS = [tests]

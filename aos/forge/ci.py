"""Read hosted CI for one head. Never dispatch, rerun or wait.

``observe`` returns three things that callers must keep apart:

* ``checks``: what ran, normalized once from check runs and commit statuses,
  at most one row (the latest attempt) per check identity.
* ``expected``: what the target requires. ``known`` is False when discovery
  failed. Callers then cannot claim full coverage.
* ``coverage``: whether each read finished. Every gap names its source and cause.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from urllib.parse import quote

from aos.observe import trace

from .transport import ForgeError, RulesPlanUnavailable

# Native check-run conclusions mapped to the shared states. The original
# conclusion stays on the row.
_CONCLUSIONS = {
    "success": "passed",
    "neutral": "skipped",
    "skipped": "skipped",
    "failure": "failed",
    "timed_out": "failed",
    "startup_failure": "failed",
}
_STATUSES = {
    "success": "passed",
    "failure": "failed",
    "error": "failed",
    "pending": "pending",
}
_ACTIONS_URL = re.compile(r"/actions/runs/(\d+)(?:/job/(\d+))?")
_HEAD = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class Gap:
    """An unread or partly read source.

    source: check_runs, statuses, runs, attempts or required.
    reason: partial, forbidden, not_found, rate_limited, unavailable,
    plan_unavailable, uncertain, malformed, head_mismatch or unsupported.
    """

    source: str
    reason: str
    detail: str = ""


@dataclass(frozen=True)
class Coverage:
    complete: bool
    gaps: tuple[Gap, ...] = ()

    def complete_for(self, source: str) -> bool:
        return all(gap.source != source for gap in self.gaps)


@dataclass(frozen=True)
class Check:
    source: str  # "check_run" or "status"
    id: str  # "check_run:<id>" or "status:<context>"
    name: str
    state: str  # passed, failed, pending, skipped or unknown
    status: str | None  # native status; None for commit statuses
    conclusion: str | None  # native conclusion or commit status state
    head: str
    url: str | None
    app_id: int | None = None
    app: str | None = None
    run_id: int | None = None
    job_id: int | None = None
    attempt: int | None = None  # None when unknown or not an Actions job
    workflow_id: int | None = None
    started_at: str | None = None
    completed_at: str | None = None
    required: bool | None = None  # None when the required set is unknown
    superseded: tuple[str, ...] = ()  # ids of earlier attempts this row replaces


@dataclass(frozen=True)
class Run:
    id: int
    attempt: int
    workflow_id: int | None
    path: str | None
    name: str | None
    event: str | None
    branch: str | None
    head: str
    status: str | None
    conclusion: str | None
    url: str | None
    created_at: str | None
    updated_at: str | None


@dataclass(frozen=True)
class Requirement:
    context: str
    app_id: int | None  # None accepts any source
    source: str  # "ruleset" or "protection"
    checks: tuple[str, ...] = ()  # ids of matching observed checks


@dataclass(frozen=True)
class Expected:
    known: bool
    requirements: tuple[Requirement, ...] = ()


@dataclass(frozen=True)
class Observation:
    head: str
    target: str
    checks: tuple[Check, ...]
    runs: tuple[Run, ...]
    expected: Expected
    coverage: Coverage

    def missing(self) -> tuple[Requirement, ...]:
        """Requirements with no matching observed check. Meaningful when expected.known."""
        return tuple(r for r in self.expected.requirements if not r.checks)

    def find(
        self, *, run_id: int, attempt: int | None = None, job_id: int | None = None
    ):
        """Resolve a check by Actions identity. Never guess from a name."""
        found = [
            c
            for c in self.checks
            if c.run_id == run_id
            and (attempt is None or c.attempt == attempt)
            and (job_id is None or c.job_id == job_id)
        ]
        return found[0] if len(found) == 1 else None

    def dispatched(
        self, workflow: str, event: str = "workflow_dispatch"
    ) -> tuple[Run, ...]:
        """Runs of one workflow file on this head, for pinning a dispatch observation."""
        return tuple(
            r
            for r in self.runs
            if r.event == event
            and r.path is not None
            and r.path.split("@")[0] == workflow
        )


@dataclass
class _Reads:
    gaps: list = field(default_factory=list)


def _gap(source: str, exc: ForgeError, detail: str = "") -> Gap:
    if isinstance(exc, RulesPlanUnavailable):
        return Gap(source, "plan_unavailable", "branch rules")
    code = re.search(r"\((\d{3})\)", str(exc))
    status = int(code[1]) if code else None
    if exc.uncertain:
        reason = "uncertain"
    elif status in (401, 403):
        reason = "forbidden"
    elif status == 404:
        reason = "not_found"
    elif status == 429:
        reason = "rate_limited"
    else:
        reason = "unavailable"
    return Gap(source, reason, detail)


def _list(client, reads, source, operation, path, key=None):
    try:
        found = client.pages(operation, path, key)
    except ForgeError as exc:
        reads.gaps.append(_gap(source, exc))
        return ()
    if not found.complete:
        reads.gaps.append(
            Gap(source, "partial", "pages incomplete; rows may be missing")
        )
    return found.items


def _int(value):
    return value if type(value) is int else None


def _str(value):
    return value if isinstance(value, str) and value else None


def _history(client, head, reads):
    runs = []
    for row in _list(
        client,
        reads,
        "runs",
        "ci.workflow_runs",
        f"actions/runs?head_sha={head}",
        "workflow_runs",
    ):
        number, attempt = _int(row.get("id")), _int(row.get("run_attempt"))
        if number is None or attempt is None or attempt < 1:
            reads.gaps.append(
                Gap("runs", "malformed", "workflow run without id or attempt")
            )
        elif row.get("head_sha") != head:
            reads.gaps.append(Gap("runs", "head_mismatch", f"run {number}"))
        else:
            runs.append(
                Run(
                    number,
                    attempt,
                    _int(row.get("workflow_id")),
                    _str(row.get("path")),
                    _str(row.get("name")),
                    _str(row.get("event")),
                    _str(row.get("head_branch")),
                    head,
                    _str(row.get("status")),
                    _str(row.get("conclusion")),
                    _str(row.get("html_url")),
                    _str(row.get("created_at")),
                    _str(row.get("updated_at")),
                )
            )
    by_id = {r.id: r for r in runs}
    return runs, by_id, _attempts(client, by_id.values(), reads)


def _attempts(client, runs, reads):
    """Map job id to attempt for runs that were rerun. Single-attempt runs need no read."""
    jobs = {}
    for run in runs:
        if run.attempt == 1:
            continue
        rows = _list(
            client,
            reads,
            "attempts",
            "ci.jobs",
            f"actions/runs/{run.id}/jobs?filter=all",
            "jobs",
        )
        for row in rows:
            job, attempt = _int(row.get("id")), _int(row.get("run_attempt"))
            if job is not None and attempt is not None and row.get("run_id") == run.id:
                jobs[job] = attempt
    return jobs


def _check_run(row, head, runs, attempts, reads):
    ident, name = _int(row.get("id")), _str(row.get("name"))
    if ident is None or name is None:
        reads.gaps.append(
            Gap("check_runs", "malformed", "check run without id or name")
        )
        return None
    if row.get("head_sha") != head:
        reads.gaps.append(Gap("check_runs", "head_mismatch", f"check run {ident}"))
        return None
    status, conclusion = _str(row.get("status")), _str(row.get("conclusion"))
    if status != "completed":
        state = "pending"
    else:
        state = _CONCLUSIONS.get(conclusion, "unknown")
    app = row.get("app") if isinstance(row.get("app"), dict) else {}
    link = _ACTIONS_URL.search(row.get("details_url") or "")
    run_id = int(link[1]) if link else None
    job_id = int(link[2]) if link and link[2] else None
    run = runs.get(run_id)
    attempt = None
    if run is not None:
        # Check run and job share an ID, so a mirrored job is already this one row.
        job_id = job_id or ident
        attempt = 1 if run.attempt == 1 else attempts.get(job_id)
        if attempt is None:
            reads.gaps.append(Gap("attempts", "unavailable", f"check run {ident}"))
    elif run_id is not None:
        reads.gaps.append(
            Gap("runs", "unavailable", f"run {run_id} for check run {ident}")
        )
    return Check(
        "check_run",
        f"check_run:{ident}",
        name,
        state,
        status,
        conclusion,
        head,
        _str(row.get("html_url")) or _str(row.get("details_url")),
        _int(app.get("id")),
        _str(app.get("slug")),
        run_id,
        job_id,
        attempt,
        run.workflow_id if run else None,
        _str(row.get("started_at")),
        _str(row.get("completed_at")),
    )


def _latest(rows):
    """Keep one row per check identity: the highest native ID is the latest attempt."""
    groups = {}
    for key, ident, check in rows:
        groups.setdefault(key, []).append((ident, check))
    kept = []
    for members in groups.values():
        members.sort(key=lambda m: m[0])
        *older, (_, last) = members
        kept.append(replace(last, superseded=tuple(c.id for _, c in older)))
    return kept


def _check_rows(client, head, reads):
    return _list(
        client,
        reads,
        "check_runs",
        "ci.check_runs",
        f"commits/{head}/check-runs?filter=all",
        "check_runs",
    )


def _checks(check_rows, head, runs, attempts, reads):
    rows = []
    for row in check_rows:
        check = _check_run(row, head, runs, attempts, reads)
        if check is not None:
            ident = int(check.id.split(":")[1])
            rows.append(((check.app_id, check.name, check.workflow_id), ident, check))
    return _latest(rows)


def _statuses(client, head, reads):
    statuses = []
    for row in _list(
        client, reads, "statuses", "ci.statuses", f"commits/{head}/statuses"
    ):
        ident, context = _int(row.get("id")), _str(row.get("context"))
        state = _str(row.get("state"))
        if ident is None or context is None or state is None:
            reads.gaps.append(
                Gap("statuses", "malformed", "status without id, context or state")
            )
            continue
        statuses.append(
            (
                context,
                ident,
                Check(
                    "status",
                    f"status:{context}",
                    context,
                    _STATUSES.get(state, "unknown"),
                    None,
                    state,
                    head,
                    _str(row.get("target_url")),
                    started_at=_str(row.get("created_at")),
                    completed_at=_str(row.get("updated_at")),
                ),
            )
        )
    # The API lists newest first. Keep the latest status per context, by native ID.
    return _latest(((c, i, s) for c, i, s in statuses))


def _app(value):
    return value if type(value) is int and value > 0 else None


def _required(client, name, branch_read, reads, skip_rules):
    """Return (requirements, known). Both sources must read cleanly for known."""
    before = len(reads.gaps)
    found = []
    if skip_rules:
        reads.gaps.append(Gap("required", "plan_unavailable", "branch rules"))
        rules = ()
    else:
        rules = _list(client, reads, "required", "ci.rules", f"rules/branches/{name}")
    for rule in rules:
        kind = rule.get("type")
        params = (
            rule.get("parameters") if isinstance(rule.get("parameters"), dict) else {}
        )
        if kind == "required_status_checks":
            for item in params.get("required_status_checks") or ():
                context = _str(item.get("context")) if isinstance(item, dict) else None
                if context is None:
                    reads.gaps.append(
                        Gap("required", "malformed", "ruleset check without context")
                    )
                else:
                    found.append(
                        Requirement(
                            context, _app(item.get("integration_id")), "ruleset"
                        )
                    )
        elif kind == "workflows":
            reads.gaps.append(
                Gap(
                    "required",
                    "unsupported",
                    "required workflow rules are not mapped to checks",
                )
            )
    try:
        branch = branch_read.result()
    except ForgeError as exc:
        reads.gaps.append(_gap("required", exc, "branch protection"))
        branch = None
    if branch is not None:
        protection = branch.get("protection") if isinstance(branch, dict) else None
        if not isinstance(protection, dict):
            reads.gaps.append(
                Gap("required", "unavailable", "branch protection not reported")
            )
        elif protection.get("enabled"):
            settings = protection.get("required_status_checks")
            if (
                isinstance(settings, dict)
                and settings.get("enforcement_level") != "off"
            ):
                modern = settings.get("checks") or ()
                for item in modern:
                    context = (
                        _str(item.get("context")) if isinstance(item, dict) else None
                    )
                    if context is None:
                        reads.gaps.append(
                            Gap(
                                "required",
                                "malformed",
                                "protection check without context",
                            )
                        )
                    else:
                        found.append(
                            Requirement(context, _app(item.get("app_id")), "protection")
                        )
                named = {r.context for r in found if r.source == "protection"}
                for context in settings.get("contexts") or ():
                    if isinstance(context, str) and context not in named:
                        found.append(Requirement(context, None, "protection"))
    return tuple(found), len(reads.gaps) == before


def _matches(requirement, check):
    if check.name != requirement.context:
        return False
    return requirement.app_id is None or check.app_id == requirement.app_id


def observe(client, head: str, target: str, *, skip_rules=False) -> Observation:
    """Read hosted CI for ``head`` and the required set for branch ``target``."""
    if not _HEAD.fullmatch(head):
        raise ValueError("expected full lowercase commit SHA")
    if not target:
        raise ValueError("expected target branch")
    reads = _Reads()
    # Five independent sources. Only workflow reruns need additional job reads.
    # Keep diagnostics local until reduction so completion order cannot affect them.
    check_reads, status_reads, required_reads = _Reads(), _Reads(), _Reads()
    name = quote(target, safe="/")
    with ThreadPoolExecutor(max_workers=4) as pool:
        run_read = trace.submit(pool, _history, client, head, reads)
        check_read = trace.submit(pool, _check_rows, client, head, check_reads)
        status_read = trace.submit(pool, _statuses, client, head, status_reads)
        branch_read = trace.submit(
            pool, client.request, "ci.branch", f"branches/{name}"
        )
        requirements, known = _required(
            client, name, branch_read, required_reads, skip_rules
        )
        runs, by_id, attempts = run_read.result()
        checks = _checks(check_read.result(), head, by_id, attempts, check_reads)
        checks.extend(status_read.result())
    reads.gaps.extend(check_reads.gaps)
    reads.gaps.extend(status_reads.gaps)
    reads.gaps.extend(required_reads.gaps)
    # Partial discovery still names requirements. It cannot show a check is optional.
    requirements = tuple(
        replace(r, checks=tuple(c.id for c in checks if _matches(r, c)))
        for r in requirements
    )
    matched = {i for r in requirements for i in r.checks}
    checks = [
        replace(c, required=True if c.id in matched else (False if known else None))
        for c in checks
    ]
    return Observation(
        head,
        target,
        tuple(sorted(checks, key=lambda c: (c.name, c.source, c.id))),
        tuple(sorted(runs, key=lambda r: r.id)),
        Expected(known, requirements),
        Coverage(not reads.gaps, tuple(reads.gaps)),
    )

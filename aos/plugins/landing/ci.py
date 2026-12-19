"""Verify CI at the PR head, independently of the queue's cached signals."""

import re
from urllib.parse import urlencode

from aos.core.api import Refused
from aos.plugins.rounds.github import _file


class Blocked(Refused):
    def __init__(self, manual, reason, command, condition):
        prefix = "manual" if manual else "green"
        super().__init__(f"landing.{prefix}_ci_required.{reason}")
        self.next_command = command
        self.condition = condition


def _rows(page, key):
    rows = page[key]
    if (
        not isinstance(rows, list)
        or type(page["total_count"]) is not int
        or len(rows) != page["total_count"]
        or len(rows) > 100
    ):
        raise ValueError
    return rows


def _positive(n):
    if type(n) is not int or n <= 0:
        raise ValueError
    return n


def _manual(forge, row, cfg, view):
    workflow = cfg.get("AOS_MERGE_CI_WORKFLOW", "")
    names = [name.strip() for name in cfg.get("AOS_MERGE_CI_JOBS", "").split(",")]
    head, repo = row["headRefOid"], forge.repo
    prefix = f"repos/{repo}"
    policy = f"gh api '{prefix}/contents/{cfg.get('_directory', '.aos')}/config/config.jsonc?ref={view.policy_tip}' -H 'Accept: application/vnd.github.raw+json'"
    if (
        not re.fullmatch(r"\.github/workflows/[a-zA-Z0-9_.-]+\.ya?ml", workflow)
        or not all(names)
        or len(set(names)) != len(names)
    ):
        raise Blocked(
            True,
            "policy",
            policy,
            "Have maintainers set AOS_MERGE_CI_WORKFLOW and AOS_MERGE_CI_JOBS on the default branch.",
        )
    if _file(forge, view.policy_tip, workflow, strip=False) != _file(
        forge, head, workflow, strip=False
    ):
        raise Blocked(
            True,
            "workflow_changed",
            f"gh pr diff {row['number']} --repo {repo}",
            "Have maintainers review the workflow separately. The PR must use the trusted workflow.",
        )
    branch = row["headRefName"]
    if not branch or row["headRepository"]["id"] != view.evidence.repository_id:
        raise Blocked(
            True,
            "source",
            f"gh pr view {row['number']} --repo {repo} --json headRefName,headRepository,headRefOid",
            "Require a head branch in the destination repository.",
        )
    params = urlencode(
        {
            "event": "workflow_dispatch",
            "branch": branch,
            "head_sha": head,
            "per_page": 100,
        }
    )
    path = f"{prefix}/actions/workflows/{workflow.split('/')[-1]}/runs?{params}"
    inspect = f"gh api '{path}'"
    runs = _rows(forge.api(path), "workflow_runs")
    if not runs:
        raise Blocked(
            True,
            "missing",
            inspect,
            "Ask a maintainer to dispatch the configured workflow on this exact PR branch and SHA.",
        )
    numbers = set()
    for run in runs:
        number = _positive(run["run_number"])
        if (
            number in numbers
            or run["event"] != "workflow_dispatch"
            or run["path"] != workflow
            or run["head_branch"] != branch
            or run["head_sha"] != head
            or any(
                run[k]["full_name"].lower() != repo
                or run[k]["node_id"] != view.evidence.repository_id
                for k in ("repository", "head_repository")
            )
        ):
            raise Blocked(
                True,
                "mismatch",
                inspect,
                "Verify the repository, workflow path, branch and SHA of the dispatched run.",
            )
        numbers.add(number)
    latest = max(runs, key=lambda r: r["run_number"])
    run_id = _positive(latest["id"])
    attempt = _positive(latest["run_attempt"])
    command = f"gh run view {run_id} --repo {repo} --attempt {attempt} --json headSha,status,conclusion,jobs"
    if latest["status"] != "completed":
        raise Blocked(
            True,
            "pending",
            command,
            "Wait for completion before requesting another grant.",
        )
    if latest["conclusion"] != "success":
        raise Blocked(
            True,
            "failed",
            command,
            "Resolve the latest failed run before requesting another grant.",
        )
    # A rerun keeps its original run number. A still-running or later
    # unsuccessful attempt on an older dispatch conflicts with this success.
    if any(
        run is not latest
        and (
            run["status"] != "completed"
            or (
                run["conclusion"] != "success"
                and run["updated_at"] >= latest["updated_at"]
            )
        )
        for run in runs
    ):
        raise Blocked(
            True,
            "conflict",
            inspect,
            "Resolve conflicting reruns before a fresh dispatch.",
        )
    jobs = _rows(
        forge.api(
            f"{prefix}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
        ),
        "jobs",
    )
    passed = set()
    for job in jobs:
        if (
            job["run_id"] != run_id
            or job["run_attempt"] != attempt
            or job["head_sha"] != head
            or job["status"] != "completed"
            or job["conclusion"] != "success"
            or job["name"] in passed
        ):
            raise Blocked(
                True,
                "job_conflict",
                command,
                "Resolve failed, incomplete or ambiguous jobs on the latest attempt.",
            )
        passed.add(job["name"])
    if not passed.issuperset(names):
        raise Blocked(
            True,
            "missing_job",
            command,
            "Verify exact required job names against AOS_MERGE_CI_JOBS.",
        )
    if _rows(forge.api(path), "workflow_runs") != runs:
        raise Blocked(
            True,
            "changed",
            inspect,
            "Wait for the current attempt to settle before checking again.",
        )
    return {"state": "manual", "run": run_id, "attempt": attempt}


def verify(forge, row, cfg, view, required):
    manual = cfg.get("AOS_MERGE_CI_START") == "manual"
    rollup = row["last"]["nodes"][0]["commit"]["statusCheckRollup"]
    inspect = f"gh pr checks {row['number']} --repo {forge.repo}"
    if rollup is not None:
        # Pagination has already checked completeness and head identity.
        checks = rollup["contexts"]["nodes"]
        states = [rollup["state"]]
        for check in checks:
            if check["__typename"] == "CheckRun":
                states.append(
                    check["conclusion"] if check["status"] == "COMPLETED" else "PENDING"
                )
            elif check["__typename"] == "StatusContext":
                states.append(check["state"])
            else:
                raise Refused("landing.invalid_github_evidence")
        if any(state not in ("SUCCESS", "EXPECTED", "PENDING") for state in states):
            raise Blocked(
                manual,
                "failed",
                inspect,
                "Resolve the failed checks on the current PR head.",
            )
        if any(state != "SUCCESS" for state in states):
            raise Blocked(
                manual, "pending", inspect, "Wait for checks to finish on this head."
            )
        if not checks and not manual:
            raise Blocked(
                manual, "missing", inspect, "Verify the check contexts on this head."
            )
        if (
            not manual
            or checks
            and not (cfg.get("AOS_MERGE_CI_WORKFLOW") or cfg.get("AOS_MERGE_CI_JOBS"))
        ):
            return {"state": "success"}
    elif not required:
        return {"state": "exempt"}
    if manual:
        try:
            return _manual(forge, row, cfg, view)
        except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
            raise Blocked(
                True,
                "incomplete",
                f"gh run list --repo {forge.repo} --commit {row['headRefOid']}",
                "Check Actions access and complete workflow and job evidence.",
            ) from exc
    raise Blocked(
        False,
        "missing",
        inspect,
        "Restore checks on this head. For manual Actions proof, maintainers must configure AOS_MERGE_CI_START, AOS_MERGE_CI_WORKFLOW and AOS_MERGE_CI_JOBS on the default branch.",
    )

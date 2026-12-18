"""Publish completed test-broker runs for a PR head. Nothing here starts tests.

Records handed to ``evidence.publish(api, pr, provider, records)`` are dicts with
``head, suite, run, attempt (int), started, result`` and optional ``completed``,
``environment``, ``inputs``, ``total/passed/failed/skipped`` (ints, all or none),
``skill`` and ``agent``. ``base``, ``candidate`` and ``definition`` stay unset: the
broker does not know them. Imports of sibling modules are lazy so this plugin can load
beside the others.
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime

import click

from aos.forge import ForgeError
from aos.observe import trace

from .runtime import action

PROVIDER = "test-broker"
SCHEMA = "test-broker-usage/2"
HISTORY = 3  # newest eligible runs kept per suite
_SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
_NUMBER = click.IntRange(1, 2147483647)
_DAYS = click.IntRange(1, 366)


def _checkout():
    from .runtime import checkout

    return checkout()


def _forge():
    from .context import forge

    return forge()


def _evidence():
    from . import evidence

    return evidence


def _git(root, *args):
    try:
        out = subprocess.run(
            ["git", *args],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _usage(root, repo, days):
    """Read the broker's run history. The call reads runs.db and never admits a run."""
    if not shutil.which("test-broker"):
        raise click.ClickException("test-broker is not on the PATH.")
    try:
        out = subprocess.run(
            [
                "test-broker",
                "usage",
                "--runs",
                "--json",
                "--no-color",
                "--days",
                str(days),
                "--repo",
                repo,
            ],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
        )
        data = json.loads(out.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise click.ClickException(
            "test-broker usage failed. Inspect with test-broker doctor."
        ) from exc
    if out.returncode or not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise click.ClickException(
            f"test-broker did not answer with {SCHEMA}. Inspect with test-broker doctor."
        )
    runs = data.get("runs")
    if not isinstance(runs, list):
        raise click.ClickException(
            "test-broker usage listed no runs. Inspect with test-broker doctor."
        )
    return runs


def _instant(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("timestamp requires timezone")
    return (
        moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _counts(run):
    shards = run.get("shards")
    if not isinstance(shards, list) or not shards:
        return {}
    total = dict.fromkeys(("passed", "failed", "skipped"), 0)
    for shard in shards:
        log = shard.get("log") if isinstance(shard, dict) else None
        tests = log.get("tests") if isinstance(log, dict) else None
        if not isinstance(tests, dict):
            return {}
        for key in total:
            value = tests.get(key)
            if type(value) is not int or value < 0:
                return {}
            total[key] += value
    return {"total": sum(total.values()), **total}


def _record(run, head, tree):
    """Return (record, None) for a verified completed run of this head, else (None, reason)."""
    if run.get("tree") != tree:
        return None, "tree differs from the head: dirty or unverified"
    if run.get("endedHow") != "done" or not run.get("endedAt"):
        return None, "run did not complete"
    if run.get("shape") != "whole":
        return None, "narrowed run"
    code = run.get("exitCode")
    if type(code) is not int or code == 3 or code > 127 or code < 0:
        return None, "exit code is not a test result"
    if not run.get("suite") or not run.get("id"):
        return None, "run lacks a suite or id"
    try:
        started, completed = _instant(run["startedAt"]), _instant(run["endedAt"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None, "run has no valid times"
    row = {
        "head": head,
        "suite": run["suite"],
        "run": run["id"],
        "attempt": 1,
        "started": started,
        "completed": completed,
        "result": "passed" if code == 0 else "failed",
        "environment": str(run.get("where") or "unknown"),
        "inputs": f"tree:{tree}",
        **_counts(run),
    }
    return row, None


def select(runs, head, tree, repo, *, suites=()):
    """Pick publishable records. Returns (records, skipped, older)."""
    records, skipped, older = [], [], 0
    for run in runs:
        if not isinstance(run, dict):
            continue
        if run.get("head") != head or str(run.get("repo", "")).lower() != repo.lower():
            older += 1
            continue
        if suites and run.get("suite") not in suites:
            continue
        row, reason = _record(run, head, tree)
        if row:
            records.append(row)
        elif reason:
            skipped.append(
                {"run": str(run.get("id")), "suite": run.get("suite"), "reason": reason}
            )
    records.sort(key=lambda r: (r["suite"], r["started"], r["run"]))
    kept = []
    for suite in dict.fromkeys(r["suite"] for r in records):
        kept.extend([r for r in records if r["suite"] == suite][-HISTORY:])
    return kept, skipped, older


def _gather(api, pr, *, days, suites=(), skill=None, agent=None):
    root = _checkout()
    head = pr.head
    if not _SHA.fullmatch(head or ""):
        raise click.ClickException(
            f"PR head unavailable. Inspect with aos pr status {pr.number}"
        )
    tree = _git(root, "rev-parse", "--verify", "--quiet", f"{head}^{{tree}}")
    runs = _usage(root, api.repository.name, days)
    if not tree:
        # Without the head's tree no run can be verified. Never relabel.
        records, skipped, older = [], [], 0
        for run in runs:
            if isinstance(run, dict) and run.get("head") == head:
                skipped.append(
                    {
                        "run": str(run.get("id")),
                        "suite": run.get("suite"),
                        "reason": "head not in checkout",
                    }
                )
        return [], skipped, older, head
    records, skipped, older = select(
        runs, head, tree, api.repository.name, suites=suites
    )
    extra = {k: v for k, v in (("skill", skill), ("agent", agent)) if v}
    for row in records:
        row.update(extra)
    return records, skipped, older, head


def _lines(pr, records):
    return [
        f"#{pr.number} · {r['suite']} · {r['result']} · reported on {r['head'][:7]} · run {r['run']}"
        for r in records
    ]


def _report(api, pr, records, skipped, head, suites):
    found = {r["suite"] for r in records}
    missing = [
        {"suite": s, "reason": "no verified completed run for this head"}
        for s in suites
        if s not in found
    ]
    result = {
        "pr": pr.number,
        "head": head,
        "provider": PROVIDER,
        "published": [],
        "skipped": skipped,
        "missing": missing,
        "warnings": [],
        "summary": [],
        "next": None,
    }
    if not records:
        result["warnings"].append(
            f"No verified completed {PROVIDER} run covers {head[:7]}."
        )
        result["next"] = (
            "If evidence is required, check the repository's full-suite run for this head. "
            f"After it completes, run aos test-broker publish {pr.number}."
        )
        return result
    retry = f"aos test-broker publish {pr.number}"
    try:
        outcome = _evidence().publish(api, pr, PROVIDER, records)
    except ForgeError as exc:
        result["warnings"].append(
            f"Publication unconfirmed: {exc}. Inspect with aos pr tests {pr.number}"
        )
        result["next"] = retry
        return result
    if outcome["state"] not in ("observed", "unchanged"):
        result["warnings"].append(outcome["detail"])
        result["next"] = retry
        return result
    result["published"] = records
    result["outcome"] = outcome
    result["summary"] = _lines(pr, records)
    trace.event(
        "broker.result",
        pr=pr.number,
        count=len(records),
        result="committed",
    )
    return result


def backfill(api, pr, *, days=7):
    """Publish matching completed runs before a PR action. Never raises for a gap.

    Hook modules for ``pr.ready``, ``pr.approve`` and ``pr.request-changes`` call this.
    """
    try:
        records, skipped, _, head = _gather(api, pr, days=days)
        return _report(api, pr, records, skipped, head, ())
    except (ForgeError, click.ClickException, OSError, ValueError) as exc:
        message = getattr(exc, "message", None) or str(exc)
        return {
            "pr": pr.number,
            "head": pr.head,
            "provider": PROVIDER,
            "published": [],
            "skipped": [],
            "missing": [],
            "warnings": [f"Test publication skipped: {message}"],
            "summary": [],
            "next": f"aos test-broker publish {pr.number}",
        }


@action("test-broker.publish", write=True)
@click.argument("number", type=_NUMBER)
@click.option(
    "--days", type=_DAYS, default=7, show_default=True, help="Broker history to read."
)
@click.option(
    "--suite",
    "suites",
    multiple=True,
    help="Publish only this suite; report it missing if absent.",
)
@click.option("--skill", help="Attribution skill.")
@click.option("--agent", help="Attribution agent.")
def publish(number, days, suites, skill, agent):
    """Report completed test-broker runs for the PR head. Starts no tests."""
    api = _forge()
    pr = api.pull(number)
    records, skipped, _, head = _gather(
        api, pr, days=days, suites=suites, skill=skill, agent=agent
    )
    with trace.span("broker.publish", kind="client", pr=number, count=len(records)):
        result = _report(api, pr, records, skipped, head, suites)
    if result["next"] and result["next"].startswith("aos test-broker publish"):
        raise click.ClickException(
            " ".join(result["warnings"]) + f" Retry with {result['next']}"
        )
    return result


ACTIONS = [publish]

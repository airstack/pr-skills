"""Publish only fixed public summaries of a verified owner review."""

import shlex

import click
import msgspec

from aos.core.api import Refused
from aos.core.cli_fields import NUMBER, target
from aos.core.context import deliver
from aos.core.registry import digest
from aos.plugins.board.github import GitHub
from aos.plugins.tags.publication import publish

from .github import observe


def review_target(fn):
    fn = click.option("--repo", help="Defaults to the enrolled repository.")(fn)
    fn = click.option(
        "--issue",
        "issues",
        multiple=True,
        type=NUMBER,
        help="Defaults to assigned issues.",
    )(fn)
    return target(fn)


def destination(workspace, repo):
    if not workspace.managed or not workspace.receiver:
        raise click.UsageError("Publishing requires an enrolled owner.")
    repo = repo or workspace.repository
    workspace.verify_repository(repo)
    return GitHub(repo)


def assigned(authority, pr, issues):
    raw = authority.state.read(f"classification/{pr}")[1]
    policy = msgspec.json.decode(raw)["body"] if raw else {}
    expected = policy.get("issues", [])
    if issues and sorted(issues) != expected:
        raise Refused("review.issues_changed")
    return expected, policy.get("base")


def announce(
    authority, forge, result, head, issues, *, start=False, ids=(), evidence=None
):
    """Return the original plan or summary even when publication needs recovery."""
    data = result.data
    pr, plan = data["pr"], data["plan"]
    action = "round-start" if start else "verdict"
    verdict = None if start else data["status"]
    intent = digest([forge.repo, pr, plan, head, action, verdict])
    body = f"Review started at {head}." if start else f"Review of {head}."
    if ids:
        body += " Blocking findings: " + ", ".join(
            f"https://github.com/{forge.repo}/pull/{pr}#issuecomment-{cid}"
            for cid in sorted(ids)
        )
    command = [
        "aos",
        "pr",
        "review",
        "status",
        str(pr),
        "--repo",
        forge.repo,
        "--head",
        head,
        "--plan",
        plan,
        "--publish",
    ]
    for issue in issues:
        command.extend(["--issue", str(issue)])
    if start:
        command.append("--round-start")
    for cid in ids:
        command.extend(["--finding", str(cid)])
    try:
        receipt = publish(
            authority,
            forge,
            action,
            pr,
            head,
            intent,
            body,
            plan=plan,
            verdict=verdict,
            issues=issues,
            ids=ids,
            evidence=evidence,
        )
    except (Refused, OSError) as exc:
        receipt = msgspec.structs.replace(
            result,
            outcome="refused" if isinstance(exc, Refused) else "unknown",
            code=str(exc) if isinstance(exc, Refused) else "tag.reconcile_destination",
            data={},
        )
    details = {
        **data,
        "publication": {"action": action, "intent": intent, **receipt.data},
    }
    if receipt.exit_code:
        details["next_command"] = shlex.join(command)
    deliver(msgspec.structs.replace(receipt, data=details))


def aggregate(
    workspace, operation, pr, head, repo, issues, plan, *, start=False, ids=()
):
    forge = destination(workspace, repo)
    with workspace.authority() as authority:
        issues, _ = assigned(authority, pr, issues)
        evidence = observe(forge, pr, issues, head)
        result = authority.provider_call(
            operation, {"pr": pr, "head": head, "plan": plan, "evidence": evidence}
        )
        if result.exit_code:
            deliver(result)
        status = result.data["status"]
        if status == "stale" or (not start and status == "pending"):
            raise Refused(result.data.get("reason") or "review.incomplete_results")
        if ids and (status != "blocked" or start):
            raise click.UsageError("Use --finding only with a blocked verdict.")
        if status == "blocked" and not start and not ids:
            raise click.UsageError(
                "Supply --finding for each verified public finding comment ID."
            )
        announce(
            authority,
            forge,
            result,
            head,
            issues,
            start=start,
            ids=ids,
            evidence=evidence,
        )

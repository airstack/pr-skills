"""Small PR actions over the same evidence seen by the owner and scheduler."""

from shlex import join
from time import time

import click

from aos.forge import ForgeError
from aos.native.accounts import trusted

from . import broker, evidence
from .cache import Cache
from .context import forge
from .issues import issue_summary
from .review_history import review_summary
from .runtime import action, checkout

_number = click.IntRange(min=1)


def facts(api, pr):
    comments = api.comments(pr.number)
    reviews = review_summary(api, pr, comments.items)
    if not comments.complete:
        reviews["signoff"] = reviews["complete"] = False
    tests = evidence.summary(api, pr, comments.items, complete=comments.complete)
    return reviews, tests


def brief(api, pr):
    reviews, tests = facts(api, pr)
    links = issue_summary(api, pr)
    openings = reviews["openings"]
    if pr.merged_at:
        step = f"aos pr issues {pr.number}" if links["followups"] else None
    elif pr.draft:
        step = f"aos pr ready {pr.number}"
    elif reviews["findings"]:
        step = f"Return findings to the implementer. Inspect aos pr reviews {pr.number}"
    elif openings:
        final = all(k in reviews["policy"]["final"] for k in openings)
        role = "a fresh high-effort security reviewer" if final else "a reviewer"
        step = f"Ask {role} to run aos pr review {pr.number}" + (
            " --cold" if final else ""
        )
    else:
        step = pinned(pr, "squash")
    return {
        "pr": pr.number,
        "head": pr.head,
        "url": pr.url,
        "state": "merged" if pr.merged_at else "draft" if pr.draft else pr.state,
        **links,
        "openings": openings,
        "active": reviews["active"],
        "findings": reviews["findings"],
        "approved": reviews["approved"],
        "signoff": reviews["signoff"],
        "attribution": reviews["attribution"],
        "review_coverage": "complete" if reviews["complete"] else "partial",
        "guidance": reviews["policy"]["decisions"],
        "tests": tests["detail"],
        "test_state": tests["state"],
        "missing_required": [
            s["suite"]
            for s in tests.get("suites", ())
            if any(r.get("required") and r["state"] == "missing" for r in s["rows"])
        ],
        "warnings": links["warnings"] + reviews["policy"]["warnings"],
        "next": step,
    }


@action("pr.status", write=False)
@click.argument("number", type=_number)
def status(number):
    """Inspect current scope, issue links, reviews and validation."""
    api = forge()
    return brief(api, api.pull(number))


@action("pr.ready", write=True)
@click.argument("number", type=_number)
@click.option("--new", is_flag=True)
def ready(number, new):
    """Publish the current revision for review and show missing evidence."""
    api = forge()
    pr = api.pull(number)
    if pr.state != "open":
        return brief(api, pr)
    if pr.draft:
        outcome = api.ready(pr)
        if outcome.state != "observed":
            raise click.ClickException(
                f"{outcome.state}: {outcome.reason or outcome.inspection}"
            )
        now = api.pull(number)
        if now.head != pr.head or now.target != pr.target or now.draft:
            return {
                "pr": number,
                "state": "changed during publication",
                "next": f"aos pr status {number}",
            }
        pr = now
    marker = f"<!-- aos v2 action=ready head={pr.head} base={pr.base} -->"
    comments = api.comments(number)
    warnings = []
    if new or not any(c.body.startswith(marker) for c in comments.items):
        if not new and not comments.complete:
            warnings.append(
                f"Partial history. Inspect aos pr status {number} before aos pr ready {number} --new"
            )
        else:
            result = api.comment(
                pr, marker + f"\nReady for review at {pr.head[:12]}.", marker=marker
            )
            if result.state != "observed":
                warnings.append(
                    f"Ready marker {result.state}. Inspect {result.inspection}"
                )
    settings = (trusted(checkout()) or {}).get("testBroker")
    if isinstance(settings, dict) and settings.get("enabled") is True:
        warnings.extend(broker.backfill(api, pr)["warnings"])
    result = brief(api, pr)
    result["warnings"].extend(warnings)
    return result


def pinned(pr, method):
    return join(
        [
            "aos",
            "pr",
            "merge",
            str(pr.number),
            "--repo",
            pr.repository.name,
            "--target",
            pr.target,
            "--head",
            pr.head,
            "--method",
            method,
        ]
    )


def concerns(state):
    warnings = []
    if state["state"] == "draft":
        warnings.append("draft")
    if state["review_coverage"] == "complete" and not state["signoff"]:
        warnings.append("outstanding review or findings")
    if state["test_state"] in {"failed", "pending"}:
        warnings.append("tests " + state["test_state"])
    if state.get("missing_required"):
        warnings.append(
            "required checks missing: " + ", ".join(state["missing_required"])
        )
    return warnings


@action("pr.merge", write=True)
@click.argument("number", type=_number)
@click.option("--head")
@click.option("--target")
@click.option(
    "--method", type=click.Choice(["merge", "squash", "rebase"]), default="squash"
)
@click.option("--override", metavar="REASON")
def merge(number, head, target, method, override):
    """Merge the observed head once, then check intended issue closures."""
    api = forge()
    pr = api.pull(number)
    if (head and head != pr.head) or (target and target != pr.target):
        raise click.ClickException(
            f"Head or target changed. Inspect aos pr status {number}"
        )
    if pr.merged_at:
        return {"merged": pr.merge_commit, **issue_summary(api, pr)}
    if pr.state != "open":
        raise click.ClickException(f"PR #{number} is closed.")
    state = brief(api, pr)
    reasons = concerns(state)
    cache = Cache.for_checkout(checkout(), pr.repository.id)
    lease = cache.begin_refresh("landing/" + pr.target, now=time(), max_age=0)
    try:
        if lease.state == "busy":
            reasons.append("another submission may be moving this target")
        if reasons and not (override or "").strip():
            return {
                **state,
                "concerns": reasons,
                "submitted": False,
                "next": f"aos watch --pr {number}",
                "proceed": pinned(pr, method) + ' --override "<reason>"',
            }
        if override:
            cache.save_receipt(
                f"override/{number}/{pr.head}/{time()}",
                {"reason": override, "concerns": reasons},
            )
        outcome = api.merge(pr, method=method)
    finally:
        if lease.state == "owner":
            cache.finish_refresh(lease, None)
    if outcome.state != "observed":
        raise click.ClickException(
            f"{outcome.state}: {outcome.reason or 'inspect before retry'}. {outcome.inspection}"
        )
    result = {
        "pr": number,
        "merged": outcome.identity,
        "head": pr.head,
        "target": pr.target,
        "concerns": reasons,
        "warnings": state["warnings"],
    }
    try:
        if override:
            marker = f"<!-- aos v2 action=exception head={pr.head} -->"
            posted = api.landing_note(
                pr,
                marker
                + "\nLanding exception recorded. Review and test evidence unchanged.",
                marker=marker,
            )
            if posted.state != "observed":
                result["warnings"].append(f"Exception marker {posted.state}.")
        after = api.pull(number)
        links = issue_summary(api, after)
        result["warnings"].extend(links.pop("warnings"))
        result.update(links)
        if not after.merged_at or result["followups"]:
            result["next"] = f"aos pr issues {number}"
    except ForgeError:
        result["warnings"].append(
            f"Merge observed. Check links with aos pr issues {number}."
        )
    return result


ACTIONS = [status, ready, merge]

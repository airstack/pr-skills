"""Read the GitHub gates in one bounded view. No network call holds a state lock."""

import re

from aos.core.api import Refused
from aos.core.registry import digest
from aos.plugins.rounds.github import ENV, _file, tip

from . import asis, gates, pagination, resolutions

CLOSE = re.compile(
    r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?\s*(?:([\w.-]+/[\w.-]+|https?://github\.com/[\w.-]+/[\w.-]+/issues/))?(?:#|(?<=/))(\d+)\b",
    re.IGNORECASE,
)
TAG = re.compile(r"^\s*<!-- @aos (.*?) -->", re.MULTILINE)


def _nodes(connection):
    nodes = connection["nodes"]
    if (
        not isinstance(nodes, list)
        or type(connection["totalCount"]) is not int
        or len(nodes) != connection["totalCount"]
        or not all(isinstance(n, dict) for n in nodes)
    ):
        raise Refused("landing.incomplete_github_page")
    return nodes


def _closed(text, repo):
    numbers = set()
    for target, n in CLOSE.findall(text):
        if target and target.lower() not in (
            repo,
            f"https://github.com/{repo}/issues/",
        ):
            raise Refused("landing.cross_repository_close")
        numbers.add(int(n))
    return numbers


def closing(row, repo, expected, *, integration=False):
    linked = set()
    for issue in _nodes(row["closingIssuesReferences"]):
        if (
            issue["repository"]["nameWithOwner"].lower() != repo
            or issue["state"] != "OPEN"
            or type(issue["number"]) is not int
            or issue["number"] in linked
        ):
            raise Refused("landing.wrong_closing_target")
        linked.add(issue["number"])
    declared = _closed(row["body"], repo)
    commits = _nodes(row["commits"])
    if not commits or row["headRefOid"] not in {r["commit"]["oid"] for r in commits}:
        raise Refused("landing.missing_head_commit")
    trailers = set()
    for node in commits:
        trailers.update(_closed(node["commit"]["message"], repo))
    # GitHub may omit closing references when landing on a non-default
    # integration branch. Always verify explicit intent and reject extras.
    if (
        declared != set(expected)
        or not trailers <= declared
        or not linked <= declared
        or (not integration and linked != declared)
    ):
        raise Refused("landing.closing_intent_mismatch")


def ci(row, manual, *, required):
    nodes = row["last"]["nodes"]
    if len(nodes) != 1 or nodes[0]["commit"]["oid"] != row["headRefOid"]:
        raise Refused("landing.unknown_ci_head")
    rollup = nodes[0]["commit"]["statusCheckRollup"]
    if rollup is None and not required:
        return
    checks = _nodes(rollup["contexts"]) if rollup is not None else []
    if (
        not checks
        or rollup["state"] != "SUCCESS"
        or any(
            not (
                (
                    check["__typename"] == "CheckRun"
                    and check["status"] == "COMPLETED"
                    and check["conclusion"] == "SUCCESS"
                )
                or (
                    check["__typename"] == "StatusContext"
                    and check["state"] == "SUCCESS"
                )
            )
            for check in checks
        )
    ):
        raise Refused(
            "landing.manual_ci_required" if manual else "landing.green_ci_required"
        )


def _tag(body):
    found = TAG.findall(body)
    if not found and "<!-- @aos " not in body:
        return {}
    if len(found) != 1 or body.count("<!-- @aos ") != 1:
        raise Refused("landing.ambiguous_tag")
    pairs = [field.split("=", 1) for field in found[0].split()]
    if not all(len(pair) == 2 for pair in pairs) or len(dict(pairs)) != len(pairs):
        raise Refused("landing.ambiguous_tag")
    tag = dict(pairs)
    if tag.get("v") != "2" or not tag.get("agent") or not tag.get("action"):
        raise Refused("landing.unverified_tag")
    return tag


def signoff(row, plan):
    if any(thread["isResolved"] is not True for thread in _nodes(row["reviewThreads"])):
        raise Refused("landing.unresolved_reviews")
    activity = []
    for key, field in (("comments", "createdAt"), ("reviews", "submittedAt")):
        for item in _nodes(row[key]):
            if not item[field] or not item["updatedAt"]:
                raise Refused("landing.unknown_activity")
            activity.append(
                (max(item[field], item["updatedAt"]), key, item, _tag(item["body"]))
            )
    activity.sort(key=lambda event: (event[0], event[2]["url"]))
    signed = next(
        (item for item in reversed(activity) if item[3].get("action") == "signoff"),
        None,
    )
    if not signed:
        raise Refused("landing.missing_signoff")
    stamp, channel, item, tag = signed
    if (
        channel != "comments"
        or tag.get("skill") != "pr-owner"
        or tag.get("head") != row["headRefOid"]
        or tag.get("plan") != plan
    ):
        raise Refused("landing.stale_signoff")
    for when, _, entry, fields in activity:
        if (
            entry is not item
            and when >= stamp
            and fields.get("action") != "review-release"
        ):
            raise Refused("landing.activity_after_signoff")
    proof = resolutions.resolved(activity, tag["agent"], item["author"]["login"])
    return (
        {
            "owner": tag["agent"],
            "comment": resolutions.comment_id(item["url"]),
            "login": item["author"]["login"],
            "body": digest(item["body"]),
        },
        tag["gates"].split(",") if "gates" in tag else [],
        proof,
    )


OPTIONS = {
    "AOS_MERGE_CI_START": ("auto", "manual"),
    "AOS_MERGE_ASIS_CI": ("", "yes", "no"),
    "AOS_GENERATED_CI": ("", "yes", "no"),
    "AOS_GENERATED_MATCH": ("", "any", "file"),
}
FIELDS = {
    *OPTIONS,
    "AOS_GATE_RUNNER",
    "AOS_VERIFY_CMD",
    "AOS_MERGE_NOCI_PATHS",
    "AOS_MERGE_RISK_PATHS",
    "AOS_GENERATED_PATHS",
    "AOS_GENERATED_EXCEPT",
    "AOS_GENERATED_INPUTS",
}


def policy(forge, base):
    cfg = {}
    for line in _file(forge, base, ENV).splitlines():
        start = re.match(r"^\s*(?:export\s+)?(AOS_\w+)\b", line)
        if not start or start[1] not in FIELDS:
            continue
        entry = re.fullmatch(r'(AOS_\w+)="([^"]*)"', line)
        if not entry or entry[1] in cfg:
            raise Refused("landing.invalid_policy")
        if entry[1] in OPTIONS and entry[2] not in OPTIONS[entry[1]]:
            raise Refused("landing.invalid_policy")
        cfg[entry[1]] = entry[2]
    return cfg


def inspect(forge, pr, head, plan, view, *, details=None):
    try:
        if not view.evidence.target_allowed:
            raise Refused("landing.target_not_allowed")
        cfg = policy(forge, view.tip)
        need_run = asis.require_run(forge, view, cfg)
        # Read the mutable refs last. Policy and deltas above use immutable SHAs.
        branch, row = pagination.read(
            forge, pr, head, repository_id=view.evidence.repository_id
        )
        if row["isDraft"] is True:
            raise Refused("landing.draft")
        if (
            row["state"] != "OPEN"
            or row["isDraft"] is not False
            or row["headRefOid"] != head
        ):
            raise Refused("landing.stale_head")
        target = view.evidence.target
        if (
            branch != view.default
            or row["baseRefName"] != target
            or row["baseRefOid"] != view.tip
            or (branch != target and tip(forge, branch) != view.policy_tip)
            or tip(forge, target) != view.tip
        ):
            raise Refused("landing.refresh_base_and_review")
        ci(row, cfg.get("AOS_MERGE_CI_START") == "manual", required=need_run)
        if (
            row["mergeable"] != "MERGEABLE"
            or row["mergeStateStatus"] != "CLEAN"
            or row["reviewDecision"] not in (None, "APPROVED")
            or row["autoMergeRequest"] is not None
        ):
            raise Refused("landing.not_ready")
        closing(row, forge.repo, view.evidence.issues, integration=branch != target)
        signed, required, proof = signoff(row, plan)
        job = gates.build(forge, view, pr, plan, signed, cfg, required, proof)
        if job:
            signed["receipts"] = [
                entry["receipt"] for entry in proof if "receipt" in entry
            ]
            signed["gate_key"] = digest(job)
            if details is not None:
                details.update(job)
        return signed
    except (KeyError, IndexError, ValueError, TypeError, AttributeError) as exc:
        raise Refused("landing.invalid_github_evidence") from exc

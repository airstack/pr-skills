"""Collect bounded, consistent review inputs outside a state transaction."""

import base64
import re
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import quote

import msgspec

from aos.core.api import Refused, encode
from aos.core.types import Head
from aos.plugins.protocol.pages import section

from .contracts import Branch, Evidence, File, RepositoryID
from .evidence import LEVELS, compact

DEFAULT_DOCS = "a289815929fd7726131bc62f087105db5de1a11eee4a795b6c6caeda67447972"


def _file(forge, base, path, *, strip=True):
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise Refused("review.invalid_policy_path")
    row = forge.api(f"repos/{forge.repo}/contents/{quote(path)}?ref={base}")
    if row["encoding"] != "base64" or row["type"] != "file":
        raise Refused("review.invalid_policy")
    raw = base64.b64decode(row["content"].replace("\n", ""), validate=True)
    if len(raw) != row["size"]:
        raise Refused("review.incomplete_policy")
    return raw.decode().strip() if strip else raw.decode()


def policy_dir(forge, base):
    import os

    from aos.core import layout

    bootstrap = getattr(type(forge), "bootstrap", None)
    value = bootstrap(forge, base) if bootstrap else None
    directory = layout.validate(os.environ.get("AOS_DIR", value or ".aos"))
    if value and value != directory:
        raise ValueError("trusted directory mismatch")
    return directory


def _config(forge, base):
    from aos.core import catalog, jsonc

    try:
        directory = policy_dir(forge, base)
        data = jsonc.loads(_file(forge, base, f"{directory}/config/config.jsonc"))
        catalog.validate(data)
        return {**catalog.settings(data), "_directory": directory}
    except ValueError as exc:
        raise Refused("review.invalid_policy") from exc


def _policy(forge, base, cfg):
    priorities = cfg.get("AOS_PRIORITIES", "P0 P1 P2").split()
    restricted = sorted(set(cfg.get("AOS_REVIEW_FINDINGS_ONLY", "").split()))
    if set(restricted) - set(LEVELS):
        raise Refused("review.invalid_policy")
    docs = []
    for name in ("pr-review", "docs-only-prs"):
        key = "AOS_DOC_" + name.replace("-", "_").upper()
        path, marker, heading = cfg.get(
            key, f"{cfg.get('_directory', '.aos')}/policy/{name}.md"
        ).partition("#")
        body = _file(forge, base, path)
        docs.append(section(body, heading).strip() if marker else body)
    policy = sha256(encode([priorities, restricted, docs])).hexdigest()
    exempt = bool(docs[1]) and sha256(docs[1].encode()).hexdigest() != DEFAULT_DOCS
    # The root may attest a prose-only change. A docs exemption or priority
    # rewrite is never eligible even if this PR still computes the same floor.
    rules = sha256(encode([priorities, restricted, docs[1]])).hexdigest()
    return policy, priorities, restricted, exempt, rules


def landing_policy(forge):
    """One read of the trusted policy for a whole queue diagnostic."""
    try:
        repo = forge.api(f"repos/{forge.repo}")
        default = msgspec.convert(repo["default_branch"], Branch)
        source = tip(forge, default)
        cfg = _config(forge, source)
        target = cfg.get("AOS_BASE_BRANCH") or default
        base = source
        if target != default:
            base = tip(forge, target)
            cfg = _config(forge, base)
        policy = _policy(forge, base, cfg)[0]
        if tip(forge, default) != source or (
            target != default and tip(forge, target) != base
        ):
            raise Refused("review.observation_changed")
        return {"policy": policy, "target": target}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Refused("review.invalid_observation") from exc


def _labels(row):
    if not isinstance(row["labels"], list):
        raise Refused("review.invalid_labels")
    labels = {x["name"] for x in row["labels"]}
    if any(not isinstance(name, str) or not name for name in labels):
        raise Refused("review.invalid_labels")
    return labels


def destination(row, repository):
    base = row["base"]
    repo = base["repo"]
    if repo["full_name"].lower() != repository:
        raise Refused("review.destination_mismatch")
    return (
        msgspec.convert(base["ref"], Branch),
        msgspec.convert(repo["node_id"], RepositoryID),
    )


def tip(forge, name):
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise Refused("review.invalid_ref")
    ref = forge.api(f"repos/{forge.repo}/git/ref/heads/{quote(name, safe='/')}")
    if ref["ref"] != f"refs/heads/{name}":
        raise Refused("landing.refresh_base_and_review")
    return msgspec.convert(ref["object"]["sha"], Head)


def _identity(row, pr, repository):
    if row["number"] != pr or row["state"] != "open":
        raise Refused("review.closed_or_wrong_pr")
    count = row["changed_files"]
    if type(count) is not int or not 1 <= count <= 3000:
        raise Refused("review.incomplete_files")
    depth = re.findall(r"(?im)^Review depth:[ \t]*([^\r\n]*)", row["body"] or "")
    return (
        msgspec.convert(row["head"]["sha"], Head),
        msgspec.convert(row["base"]["sha"], Head),
        count,
        depth,
        _labels(row),
        *destination(row, repository),
        msgspec.convert(row["base"]["repo"]["default_branch"], Branch),
    )


@dataclass(frozen=True)
class Observation:
    """The tip and filenames are local inputs, outside the bounded wire payload."""

    evidence: Evidence
    tip: str
    files: tuple[File, ...]
    default: str
    policy_tip: str
    pr_base: str


def observe(forge, pr, issues, head):
    return observation(forge, pr, issues, head).evidence


def observation(forge, pr, issues, head):
    """Read review and landing inputs from one head and one base tip."""
    prefix = f"repos/{forge.repo}"
    path = f"{prefix}/pulls/{pr}"
    try:
        start = _identity(forge.api(path), pr, forge.repo)
        sha, base, count, depth, labels, target, repository_id, default = start
        if sha != head:
            raise Refused("review.stale_head")
        # The PR base cannot grant itself landing authority. Select it from
        # the default branch policy before reading any branch-specific files.
        policy_tip = tip(forge, default)
        cfg = _config(forge, policy_tip)
        allowed = target == (cfg.get("AOS_BASE_BRANCH") or default)
        pr_base = base
        if target == default:
            base = policy_tip
        elif allowed:
            base = tip(forge, target)
            cfg = _config(forge, base)
        if base != pr_base:
            # REST and GraphQL can agree on a cached base after main moves.
            # Only accept a proven fast-forward with an unchanged review diff.
            delta = forge.api(f"{prefix}/compare/{pr_base}...{base}?per_page=1")
            if (
                delta.get("status") != "ahead"
                or delta.get("base_commit", {}).get("sha") != pr_base
                or delta.get("merge_base_commit", {}).get("sha") != pr_base
            ):
                raise Refused("landing.refresh_base_and_review")
        # Stacked and review-only PRs can still be reviewed under the default
        # branch policy. Their base cannot override it or authorize a landing.
        policy, priorities, restricted, exempt, rules = _policy(
            forge, base if allowed else policy_tip, cfg
        )
        merge_base = msgspec.convert(
            forge.api(f"{prefix}/compare/{base}...{head}?per_page=1")[
                "merge_base_commit"
            ]["sha"],
            Head,
        )
        if base != pr_base:
            cached = forge.api(f"{prefix}/compare/{pr_base}...{head}?per_page=1")
            if (
                cached["merge_base_commit"]["sha"] != merge_base
                or tip(forge, target) != base
            ):
                raise Refused("landing.refresh_base_and_review")
        files = []
        for page in range(1, (count + 99) // 100 + 1):
            rows = forge.api(f"{path}/files?per_page=100&page={page}")
            if not isinstance(rows, list) or len(rows) != min(100, count - len(files)):
                raise Refused("review.incomplete_files")
            for row in rows:
                if row.get("status") == "renamed" and not row.get("previous_filename"):
                    raise Refused("review.incomplete_files")
                files.append(
                    msgspec.convert(
                        {
                            "path": row["filename"],
                            "changes": row["changes"],
                            "previous": row.get("previous_filename"),
                        },
                        File,
                    )
                )
        summary = compact(files, count)
        all_labels = labels.copy()
        for number in sorted(set(issues)):
            issue = forge.api(f"{prefix}/issues/{number}")
            if issue["number"] != number or "pull_request" in issue:
                raise Refused("review.issue_mismatch")
            all_labels.update(_labels(issue))
        priority = next((x for x in priorities if x in all_labels), None)
        if _identity(forge.api(path), pr, forge.repo) != start:
            raise Refused("review.observation_changed")
        evidence = msgspec.convert(
            {
                "head": sha,
                "base": merge_base,
                "target": target,
                "target_allowed": allowed,
                "repository_id": repository_id,
                "policy": policy,
                "policy_rules": rules,
                "changed": count,
                "summary": summary,
                "issues": issues,
                "priority": priority,
                "urgent": bool(priority and priorities[0] == priority),
                "depth": depth,
                "findings_only": restricted,
                "reports_exempt": exempt,
            },
            Evidence,
        )
        return Observation(evidence, base, tuple(files), default, policy_tip, pr_base)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Refused("review.invalid_observation") from exc


def package(path, pr, head):
    """Hash the supplied package and bind its PR and head before planning."""
    with path.open("rb") as source:
        match = re.match(
            rb"# Review package: PR #(\d+) ([a-f0-9]{40})\.\.([a-f0-9]{40})(?: |\n)",
            source.readline(256),
        )
        if not match or int(match[1]) != pr or match[3].decode() != head:
            raise Refused("review.package_mismatch")
        source.seek(0)
        hashed = sha256()
        tail = b""
        found = False
        while block := source.read(65536):
            hashed.update(block)
            if b"\n## Diff\n" in tail + block:
                found = True
            tail = block[-9:]
        if not found:
            raise Refused("review.package_incomplete")
        return hashed.hexdigest(), match[2].decode()

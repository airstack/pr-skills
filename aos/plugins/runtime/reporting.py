"""Format a public report without importing checkout details into the issue."""

import re
import sqlite3
from difflib import SequenceMatcher
from time import time_ns
from typing import get_args

from aos.core.api import Context, Refused
from aos.core.identity import actor_for
from aos.core.local_config import FIELD, primary
from aos.distribution.release import LOCK, file_at
from aos.plugins.seats import Role

DEFAULT = "airstack/pr-skills"


def destination(source):
    # A filesystem mirror has no implicit issue tracker.
    match = re.fullmatch(
        r"(?:(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/))?"
        r"([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
        source,
    )
    if match and match[1].split("/")[1] not in (".", ".."):
        return match[1]
    return None


def config(workspace):
    home = primary(workspace.root.parent)
    result = {}
    for name in ("pr-skills.env", "pr-skills.local.env"):
        path = file_at(home, ".aos-pr-skills/config/" + name)
        if not path.exists():
            continue
        seen = set()
        for line in path.read_text().splitlines():
            if not re.match(
                r"^\s*(?:export\s+)?AOS_(SKILLS_UPSTREAM|REPORT_PUBLIC_NAME)\b", line
            ):
                continue
            field = FIELD.fullmatch(line.strip())
            if not field or field[1] in seen:
                raise Refused("report.invalid_config")
            seen.add(field[1])
            result[field[1]] = field[2]
    name = result.get("AOS_REPORT_PUBLIC_NAME", "")
    if name and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", name):
        raise Refused("report.invalid_public_name")
    return destination(result.get("AOS_SKILLS_UPSTREAM", DEFAULT)), name


def reporter(workspace):
    if not workspace.receiver:
        return "operator"
    try:
        with workspace.authority(readonly=True) as auth:
            ctx = Context(None, time_ns() // 1000000, auth.state.read, production=True)
            role = actor_for(ctx, workspace.caller).role
            if role in get_args(Role):
                return "pr-" + role
    except (Refused, ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        pass
    return "unverified reporter"


def draft(workspace, checkout, title, body, kind):
    if not checkout:
        raise Refused("report.installed_checkout_required")
    repo, name = config(workspace)
    # Read the paired lock even when an unrelated skill is damaged.
    tags = [
        s[4:]
        for s in file_at(checkout, LOCK).read_text().splitlines()
        if s.startswith("tag ")
    ]
    if len(tags) != 1 or not re.fullmatch(r"v0\.9\.\d+", tags[0]):
        raise Refused("report.invalid_release")
    tag = tags[0]
    signature = " ".join(filter(None, [name, reporter(workspace)]))
    content = (
        f"**pr-skills version:** {tag}\n\n{body.strip()}\n\n– From {signature} on {tag}"
    )
    if (
        not title.strip()
        or not title.isprintable()
        or len(title) > 256
        or not body.strip()
        or len(content.encode()) > 65536
    ):
        raise Refused("report.invalid_title_or_body")
    return {
        "destination": repo,
        "title": title.strip(),
        "body": content,
        "labels": [tag, kind],
    }


def similar(forge, title):
    # Compare locally. Never send draft text to a search service.
    rows = forge.api(f"repos/{forge.repo}/issues?state=all&per_page=100")
    return [
        f"https://github.com/{forge.repo}/issues/{row['number']}"
        for row in rows
        if "pull_request" not in row
        and type(row["number"]) is int
        and SequenceMatcher(None, title.casefold(), row["title"].casefold()).ratio()
        >= 0.65
    ][:5]


def publish(forge, report):
    path = f"repos/{forge.repo}/issues"
    # One create attempt. Labels are separate so missing permissions cannot
    # turn a successful publication into a retry of the issue itself.
    issue = forge.api(path, {key: report[key] for key in ("title", "body")})
    number = issue.get("number") if isinstance(issue, dict) else None
    url = f"https://github.com/{forge.repo}/issues/{number}"
    if (
        type(number) is not int
        or number < 1
        or str(issue.get("html_url")).casefold() != url.casefold()
    ):
        raise OSError("unverified issue")
    labels = set()
    requested = []
    for label in report["labels"]:
        try:
            item = forge.api(f"repos/{forge.repo}/labels/{label}")
            if isinstance(item, dict) and item.get("name") == label:
                requested.append(label)
        except OSError:
            continue
    try:
        if requested:
            rows = forge.api(f"{path}/{number}/labels", {"labels": sorted(requested)})
            labels = {item["name"] for item in rows}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {
        "url": url,
        "issue": number,
        "unapplied_labels": sorted(set(report["labels"]) - labels),
    }

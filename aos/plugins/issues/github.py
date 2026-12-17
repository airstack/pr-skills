"""Read GitHub before planning. Never send a second draft on a missing receipt."""

from urllib.parse import quote

from aos.core.api import Refused
from aos.core.registry import digest
from aos.plugins.scheduler.github import REFS, synchronize


def issue_row(forge, number):
    row = forge.issue(number)
    if (
        not isinstance(row, dict)
        or type(row.get("number")) is not int
        or row.get("number") != number
        or "pull_request" in row
        or str(row.get("url")).lower()
        != f"https://api.github.com/repos/{forge.repo}/issues/{number}"
    ):
        raise Refused("issue.invalid_destination")
    return row


def open_issue(forge, number):
    if issue_row(forge, number).get("state") != "open":
        raise Refused("issue.not_open")


def dispatch(authority, forge, op, payload):
    open_issue(forge, payload["issue"])
    result = synchronize(authority, forge, [payload["pr"]] if payload.get("pr") else [])
    if result.exit_code:
        return result
    return authority.provider_call(op, payload)


def verify_head(forge, branch, head):
    if (
        not branch
        or branch in {".", ".."}
        or ".." in branch
        or any(c.isspace() for c in branch)
    ):
        raise Refused("issue.invalid_branch")
    row = forge.api(f"repos/{forge.repo}/branches/{quote(branch, safe='')}")
    if (
        not isinstance(row, dict)
        or row.get("name") != branch
        or not isinstance(row.get("commit"), dict)
        or row["commit"].get("sha") != head
    ):
        raise Refused("issue.branch_changed")


def destination(forge, payload, login, proposal, row):
    if not isinstance(row, dict):
        raise Refused("issue.unverified_destination")
    number = row.get("number")
    head, base = row.get("head") or {}, row.get("base") or {}
    if (
        type(number) is not int
        or number <= 0
        or row.get("state") != "open"
        or row.get("draft") is not True
        or row.get("title") != proposal["title"]
        or row.get("body") != proposal["body"]
        or not all(
            isinstance(ref, dict) and isinstance(ref.get("repo"), dict)
            for ref in (head, base)
        )
        or not isinstance(row.get("user"), dict)
        or row["user"].get("login") != login
        or head.get("ref") != proposal["head"]
        or head.get("sha") != payload["head"]
        or base.get("ref") != proposal["base"]
        or any(
            str((ref.get("repo") or {}).get("full_name")).lower() != forge.repo
            for ref in (head, base)
        )
        or str(row.get("url")).lower()
        != f"https://api.github.com/repos/{forge.repo}/pulls/{number}"
    ):
        raise Refused("issue.unverified_destination")
    return number


def publish(
    authority, forge, *, issue, request, branch, head, base, title, body, refs, publish
):
    if (
        not publish
        or not authority.store.production
        or authority.store.repository != forge.repo
    ):
        raise Refused("issue.managed_publish_required")
    if (
        not title.strip()
        or len(title) > 256
        or len(title.splitlines()) != 1
        or not base
        or branch == base
        or "<!-- aos" in body
        or "<!-- @aos" in body
        or len(body.encode()) > 32000
        or REFS.search(body)
    ):
        raise Refused("issue.invalid_draft")
    state = authority.state
    marker = digest(
        [
            state.fleet,
            state.epoch,
            forge.repo,
            authority.caller.seat,
            request,
            issue,
            branch,
        ]
    )
    tag = f"<!-- aos draft={state.fleet}:{marker} -->"
    text = f"{'Refs' if refs else 'Closes'} #{issue}\n\n{body.strip()}\n\n{tag}"
    proposal = {
        "head": branch,
        "base": base,
        "draft": True,
        "title": title,
        "body": text,
    }
    user = forge.api("user")
    login = user.get("login") if isinstance(user, dict) else None
    if not isinstance(login, str) or not login:
        raise Refused("issue.author_required")
    payload = {
        "issue": issue,
        "request": request,
        "branch": branch,
        "head": head,
        "marker": marker,
        "fingerprint": digest([login, proposal]),
    }
    open_issue(forge, issue)
    verify_head(forge, branch, head)
    result = synchronize(authority, forge)
    if result.exit_code:
        return result
    intent = authority.provider_call("issue.prepare", payload)
    if intent.exit_code or intent.data["phase"] == "done":
        return intent
    endpoint = f"repos/{forge.repo}/pulls"
    if intent.code == "committed":
        # GitHub accepts a branch name. Check both its tip before submitting and
        # the returned SHA afterwards. A change leaves an uncertain attempt.
        verify_head(forge, branch, head)
        candidate = forge.api(endpoint, proposal)
    else:
        owner = forge.repo.split("/")[0]
        rows = forge.api(
            f"{endpoint}?state=all&head={quote(owner + ':' + branch, safe='')}&per_page=100"
        )
        if (
            not isinstance(rows, list)
            or len(rows) >= 100
            or not all(
                isinstance(row, dict) and isinstance(row.get("body") or "", str)
                for row in rows
            )
        ):
            raise Refused("issue.incomplete_reconciliation")
        matches = [row for row in rows if tag in (row.get("body") or "")]
        if len(matches) != 1:
            raise Refused("issue.reconcile_required")
        candidate = matches[0]
    number = destination(forge, payload, login, proposal, candidate)
    return dispatch(authority, forge, "issue.confirm", {**payload, "pr": number})

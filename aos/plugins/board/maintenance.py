"""Check the original destination on every retry. Never infer failure from silence."""

import json

from aos.core.api import Refused
from aos.core.registry import digest

from .body import PLAN, checked, edit, version
from .github import publication_guard


def unique_report(forge, board, tag, report, login):
    expected = f"https://api.github.com/repos/{forge.repo}/issues/{board}"
    row = last = None
    for last in forge.comments(board):
        if tag in (last.get("body") or ""):
            if row is not None:
                raise Refused("board.reconcile_report")
            row = last
    if row is None or row is not last:
        raise Refused("board.reconcile_report")
    if (
        type(row.get("id")) is not int
        or row["id"] < 1
        or digest([login, row["body"]]) != report
        or str(row.get("issue_url")).lower() != expected
        or (row.get("user") or {}).get("login") != login
    ):
        raise Refused("board.invalid_report")
    return row["id"]


def maintain(authority, forge, board, action, intent, expected=None, content=None):
    with publication_guard(authority):
        return _maintain(authority, forge, board, action, intent, expected, content)


def _maintain(authority, forge, board, action, intent, expected, content):
    if not intent.strip() or len(intent.encode()) > 256:
        raise Refused("board.invalid_intent")
    if action != "heartbeat":
        content = (content or "").strip()
        if (
            not content
            or len(content.encode()) > 32000
            or "\0" in content
            or "<!-- aos" in content
            or "<!-- @aos" in content
            or "<!-- board" in content
            or (action == "plan" and PLAN in content.splitlines())
        ):
            raise Refused("board.invalid_body")
    state = authority.state
    login = forge.api("user").get("login")
    if not login:
        raise Refused("board.author_required")
    issue = forge.issue(board)
    before = checked(issue, state, forge.repo, board, login)
    endpoint = f"repos/{forge.repo}/issues/{board}"
    opened = issue["state"] == "open"
    marker = digest(["edit", state.fleet, state.epoch, authority.caller.seat, intent])
    payload = {
        "repo": digest(forge.repo),
        "board": board,
        "marker": marker,
        "fingerprint": digest([forge.repo, board, login, action, content, expected]),
    }
    closing = action == "close"
    if closing:
        tag = f"<!-- aos report={state.fleet}:{marker} -->"
        text = f"{content}\n\n{tag}"
        from aos.plugins.tags.signature import attributed

        text = attributed(authority, "pr-director", text, board, "close")
        after = before
    else:
        text = edit(issue["body"], content)
        after = version({**issue, "body": text})

    def check_open():
        active = forge.active()
        if (
            active.get("state") != "open"
            or checked(active, state, forge.repo, board, login) != before
        ):
            raise Refused("board.stale_board")

    if opened:
        check_open()
    attempt = authority.provider_call(
        "board.edit",
        {
            **payload,
            "action": action,
            "before": before,
            "after": after,
            "opened": opened,
            "report": digest([login, text]) if closing else None,
            "expected": expected,
        },
    )
    if attempt.exit_code or attempt.data["phase"] == "confirmed":
        return attempt
    if attempt.code == "committed":
        # Only the winner can transmit. A lost reply leaves a pending effect.
        if closing:
            forge.post(board, text)
        else:
            forge.api(endpoint, {"body": text}, method="PATCH")
    if closing:
        # The committed digest includes the original footer. A configuration
        # change between attempts must neither strand nor reauthorize a report.
        report = json.loads(state.read("board-edit/" + marker)[1])["report"]
        comment = unique_report(forge, board, tag, report, login)
        if before != attempt.data["before"]:
            raise Refused("board.stale_board")
        if opened:
            check_open()
        elif attempt.data["phase"] == "report":
            raise Refused("board.unexpected_closure")
        permit = authority.provider_call(
            "board.reported", {**payload, "comment": comment}
        )
        if permit.exit_code or permit.data["phase"] == "confirmed":
            return permit
        if opened and permit.code == "committed":
            forge.api(
                endpoint,
                {"state": "closed", "state_reason": "completed"},
                method="PATCH",
            )
    final = forge.issue(board)
    if (
        checked(final, state, forge.repo, board, login) != attempt.data["after"]
        or final.get("state") != ("closed" if closing else "open")
        or (closing and final.get("state_reason") != "completed")
    ):
        raise Refused("board.reconcile_destination")
    if closing:
        if unique_report(forge, board, tag, report, login) != comment:
            raise Refused("board.reconcile_report")
    else:
        before = attempt.data["after"]
        check_open()
    return authority.provider_call("board.finish", payload)

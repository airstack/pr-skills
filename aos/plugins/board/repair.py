"""Settle one interrupted board transition without publishing as the operator."""

from typing import Literal

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Number
from aos.plugins import effects

from .body import checked
from .lifecycle import LOCK
from .recovery import interrupted


class Repair(Wire):
    marker: Name
    evidence: Name
    applied: bool
    revision: Name | None = None
    observation: Name | None = None
    board: Number | None = None
    version: Name | None = None
    comment: Number | None = None


class Repaired(Wire):
    marker: Name
    phase: Literal["absent", "confirmed", "retry_close"]


def settle(ctx, p):
    receipt = "board-repair/" + digest([p.marker, p.evidence, p.applied])
    prior = ctx.get(receipt)
    if prior:
        return prior
    entry = interrupted(ctx)
    if (
        not entry
        or entry["marker"] != p.marker
        or entry["revision"] != p.revision
        or not p.observation
        or (entry["retry_close"] and not p.applied)
    ):
        raise Refused("board.not_pending")
    phase = entry["phase"]
    rotation = phase in ("create", "archive")
    path = ("board-transition/" if rotation else "board-edit/") + p.marker
    row = ctx.get(path)
    # The initial rotation effect includes issue creation. If creation succeeded
    # but the close did not, settle creation and reserve a separate archive step.
    effect = row["effect"]
    created = phase == "archive" and not row.get("archive_only")
    if not row.pop("retry_close", False):
        effects.reconcile(
            ctx,
            effects.Resolve(
                key=effect["key"],
                attempt=effect["attempt"],
                outcome="done" if p.applied or created else "absent",
                evidence=digest([p.evidence, p.observation, p.revision]),
            ),
        )
    if (not p.applied and phase in ("archive", "close")) or (
        p.applied and (phase == "report" or (phase == "create" and row["previous"]))
    ):
        # Never repeat a successful create or terminal report. The director
        # reserves a fresh managed effect when consuming this permission.
        if rotation:
            row.update(board=p.board, after=p.version, archive_only=True)
        else:
            row.update(phase="close", comment=p.comment)
        row["retry_close"] = True
        outcome = "retry_close"
    else:
        if p.applied:
            if rotation:
                row.update(complete=True, board=p.board)
            else:
                row.update(phase="confirmed")
            ctx.put(
                "board-state/current",
                {"board": None}
                if phase == "close"
                else {"board": p.board, "version": p.version},
            )
            outcome = "confirmed"
        else:
            row["absent"] = True
            outcome = "absent"
        ctx.delete(LOCK)
    ctx.put(path, row)
    result = {"marker": p.marker, "phase": outcome}
    ctx.put(receipt, result)
    return result


operation = Operation(
    "board.resolve_transition",
    Repair,
    settle,
    ("operator",),
    "board.lifecycle.resolved",
    Repaired,
    internal=True,
    replay="resource",
)


def active(forge, state):
    rows = forge.api(
        f"repos/{forge.repo}/issues?labels=active-board&state=open&per_page=3"
    )
    if not isinstance(rows, list) or len(rows) > 2:
        raise Refused("board.ambiguous_active_issues")
    found = {}
    for issue in rows:
        n = issue.get("number")
        if issue.get("state") != "open" or n in found:
            raise Refused("board.unverified_destination")
        found[n] = checked(issue, state, forge.repo, n)
    return found


def rotation_snapshot(forge, state, item, applied):
    old = item["previous"]
    open_boards = active(forge, state)
    if old:
        previous = forge.issue(old)
        closed = item["phase"] == "archive" and applied
        if (
            checked(previous, state, forge.repo, old) != item["before"]
            or previous["state"] != ("closed" if closed else "open")
            or open_boards.pop(old, None) != (None if closed else item["before"])
        ):
            raise Refused("board.stale_board")
    if item["phase"] == "create" and not applied:
        if open_boards:
            raise Refused("board.unexpected_active_issue")
        # Also reject a matching issue that was closed before recovery.
        seen = set()
        for page in range(1, 101):
            rows = forge.api(
                f"repos/{forge.repo}/issues?labels=active-board&state=all&per_page=100&page={page}"
            )
            if not isinstance(rows, list) or len(rows) > 100:
                raise Refused("board.incomplete_issues")
            for issue in rows:
                n = issue.get("number")
                if (
                    type(n) is not int
                    or n < 1
                    or n in seen
                    or str(issue.get("url")).lower()
                    != f"https://api.github.com/repos/{forge.repo}/issues/{n}"
                    or not isinstance(issue.get("body"), str)
                ):
                    raise Refused("board.incomplete_issues")
                if item["marker"] in issue["body"]:
                    raise Refused("board.marker_present")
                seen.add(n)
            if len(rows) < 100:
                if old and old not in seen:
                    raise Refused("board.incomplete_issues")
                return {"observation": digest(sorted(seen))}
        raise Refused("board.incomplete_issues")
    if len(open_boards) != 1:
        raise Refused("board.ambiguous_active_issues")
    number, version = open_boards.popitem()
    new = forge.issue(number)
    if (
        item["board"] not in (None, number)
        or item["after"] not in (None, version)
        or checked(new, state, forge.repo, number) != version
        or new["state"] != "open"
        or digest(
            [
                new["user"]["login"],
                new["title"],
                new["body"],
                forge.repo,
                item["before"],
            ]
        )
        != item["fingerprint"]
    ):
        raise Refused("board.unverified_destination")
    return {
        "board": number,
        "version": version,
        "observation": digest([old, number, version, applied]),
    }


def edit_snapshot(forge, state, item, applied):
    board = item["board"]
    issue = forge.issue(board)
    version = checked(issue, state, forge.repo, board)
    closed = applied and item["phase"] == "close"
    if (
        version != item["after" if applied else "before"]
        or issue["state"] != ("closed" if closed else "open")
        or (closed and issue.get("state_reason") != "completed")
        or active(forge, state) != ({} if closed else {board: version})
    ):
        raise Refused("board.stale_board")
    comment = None
    comment_ids = []
    if item["report"]:
        rows = list(forge.comments(board))
        if (
            type(issue.get("comments")) is not int
            or len(rows) != issue["comments"]
            or any(
                type(r.get("id")) is not int
                or r["id"] < 1
                or str(r.get("issue_url")).lower() != issue["url"].lower()
                or not isinstance(r.get("body"), str)
                or not r["body"].strip()
                for r in rows
            )
            or len({r["id"] for r in rows}) != len(rows)
        ):
            raise Refused("board.incomplete_comments")
        comment_ids = [r["id"] for r in rows]
        matches = [r for r in rows if item["marker"] in r["body"]]
        if item["phase"] == "report" and not applied:
            if matches:
                raise Refused("board.marker_present")
        elif (
            len(matches) != 1
            or matches[0] is not rows[-1]
            or item["comment"] not in (None, rows[-1]["id"])
            or digest([(rows[-1].get("user") or {}).get("login"), rows[-1]["body"]])
            != item["report"]
        ):
            raise Refused("board.invalid_report")
        else:
            comment = rows[-1]["id"]
    return {
        "board": board,
        "version": version,
        "comment": comment,
        "observation": digest(
            [
                version,
                closed,
                comment,
                comment_ids,
                issue.get("updated_at"),
                issue.get("comments"),
            ]
        ),
    }


def repair(authority, forge, item, evidence, applied):
    if item["repo"] != digest(forge.repo):
        raise Refused("board.repository_mismatch")
    inspect = (
        rotation_snapshot if item["phase"] in ("create", "archive") else edit_snapshot
    )
    args = (forge, authority.state, item, applied)
    try:
        proof = inspect(*args)
        if proof != inspect(*args):
            raise Refused("board.unstable_destination")
    except (AttributeError, TypeError, KeyError) as exc:
        raise Refused("board.unverified_destination") from exc
    return authority.provider_call(
        "board.resolve_transition",
        {
            "marker": item["marker"],
            "evidence": evidence,
            "revision": item["revision"],
            "applied": applied,
            **proof,
        },
    )

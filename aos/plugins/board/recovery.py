"""Reconcile interrupted posts without giving the collector permission to post."""

from collections import defaultdict

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Number

from .github import verify
from .lifecycle import LOCK


class ListPending(Wire):
    pass


class Pending(Wire):
    board: Number
    marker: Name
    lane: Name
    fingerprint: Name
    repo: Name
    sender: Name
    execution: Name


class Interrupted(Wire):
    marker: Name
    phase: Name
    sender: Name
    execution: Name
    repo: Name
    fingerprint: Name
    board: Number | None
    previous: Number | None
    before: Name | None
    after: Name | None
    comment: Number | None
    report: Name | None
    retry_close: bool
    revision: Name


class Outstanding(Wire):
    entries: list[Pending]
    transition: Interrupted | None = None


def interrupted(ctx):
    lock = ctx.get(LOCK)
    if not lock:
        return None
    edit = "edit" in lock
    marker = lock["edit" if edit else "marker"]
    key = ("board-edit/" if edit else "board-transition/") + marker
    row = ctx.get(key)
    effect = ctx.get("effect/" + row["effect"]["key"])
    phase = row["phase"] if edit else ("archive" if row["board"] else "create")
    return {
        "marker": marker,
        "phase": phase,
        "execution": effect["execution"],
        "revision": digest(row),
        "retry_close": row.get("retry_close", False),
        **{
            k: row.get(k)
            for k in (
                "sender",
                "repo",
                "fingerprint",
                "board",
                "previous",
                "before",
                "after",
                "comment",
                "report",
            )
        },
    }


def list_pending(ctx, p):
    entries = []
    for item in ctx.scan("board-pending/").values():
        row = ctx.get("publication/" + item["marker"])
        effect = ctx.get("effect/" + row["effect"]["key"])
        entries.append(
            {**item, "sender": row["sender"], "execution": effect["execution"]}
        )
    result = {"entries": entries}
    if item := interrupted(ctx):
        result["transition"] = item
    return result


def recover(authority, forge, pending=None):
    pending = pending or authority.provider_call("board.outstanding", {})
    if pending.exit_code:
        return pending
    boards = defaultdict(dict)
    for row in pending.data["entries"]:
        if row["repo"] != digest(forge.repo):
            raise Refused("board.repository_mismatch")
        boards[row["board"]][row["marker"]] = {
            k: v for k, v in row.items() if k not in ("sender", "execution")
        }
    missed = 0
    for number, intents in boards.items():
        if number != verify(forge.issue(number), authority.state):
            raise Refused("board.authority_mismatch")
        found = defaultdict(list)
        for comment in forge.comments(number):
            text = comment.get("body")
            login = (comment.get("user") or {}).get("login")
            if (
                not login
                or not text
                or str(comment.get("issue_url")).lower()
                != f"https://api.github.com/repos/{forge.repo}/issues/{number}"
            ):
                continue
            fingerprint = digest([login, text])
            for marker, row in intents.items():
                if (
                    fingerprint == row["fingerprint"]
                    and f"<!-- aos directive={authority.state.fleet}:{marker} lane={row['lane']} -->"
                    in text
                ):
                    found[marker].append(comment["id"])
        for marker, row in intents.items():
            if len(found[marker]) != 1:
                missed += 1
                continue
            result = authority.provider_call(
                "board.confirm", {**row, "comment": found[marker][0]}
            )
            if result.exit_code:
                missed += 1
    if missed:
        raise Refused("board.reconcile_destination")
    return pending


operations = (
    Operation(
        "board.outstanding",
        ListPending,
        list_pending,
        ("operator",),
        "board.publications.inspected",
        Outstanding,
        kind="read",
        internal=True,
    ),
)

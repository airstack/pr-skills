"""Resolve an interrupted comment only with independent operator and forge evidence."""

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.plugins import effects

from .body import checked
from .github import publication_guard
from .publication import Attempt
from .repair import repair


class Abandon(Wire):
    marker: Name
    repo: Name
    evidence: Name
    observation: Name | None


def resolve(ctx, p):
    path = "publication/" + p.marker
    pending = "board-pending/" + p.marker
    row = ctx.get(path)
    if not row or row["repo"] != p.repo or row["comment"]:
        raise Refused("board.not_pending")
    if row["phase"] == "absent":
        if row["evidence"] != p.evidence:
            raise Refused("board.conflicting_evidence")
    else:
        item = ctx.get(pending)
        if not p.observation or not item or any(row[k] != v for k, v in item.items()):
            raise Refused("board.not_pending")
        effect = row["effect"]
        proof = digest([p.marker, effect, p.evidence, p.observation])
        effects.reconcile(
            ctx,
            effects.Resolve(
                key=effect["key"],
                attempt=effect["attempt"],
                outcome="absent",
                evidence=proof,
            ),
        )
        ctx.delete(pending)
        # Keep the marker terminal. A delayed retry cannot acquire a new attempt.
        ctx.put(path, {**row, "phase": "absent", "evidence": p.evidence})
    return {"board": row["board"], "marker": p.marker, "phase": "absent"}


operation = Operation(
    "board.abandon",
    Abandon,
    resolve,
    ("operator",),
    "board.publication.abandoned",
    Attempt,
    internal=True,
    replay="resource",
)


def observation(forge, state, entry):
    board = entry["board"]

    def snapshot():
        issue = forge.issue(board)
        if (
            not isinstance(issue, dict)
            or not isinstance(issue.get("body"), str)
            or not isinstance(issue.get("user"), dict)
        ):
            raise Refused("board.unverified_destination")
        version = checked(issue, state, forge.repo, board)
        count, updated = issue.get("comments"), issue.get("updated_at")
        if (
            type(count) is not int
            or count < 0
            or not isinstance(updated, str)
            or not updated
        ):
            raise Refused("board.incomplete_comments")
        return version, count, updated

    start = snapshot()
    expected = f"https://api.github.com/repos/{forge.repo}/issues/{board}"
    seen = set()
    for row in forge.comments(board):
        number = row.get("id")
        body = row.get("body")
        if (
            type(number) is not int
            or number <= 0
            or number in seen
            or not isinstance(body, str)
            or not body.strip()
            or str(row.get("issue_url")).lower() != expected
        ):
            raise Refused("board.incomplete_comments")
        if entry["marker"] in body:
            raise Refused("board.marker_present")
        seen.add(number)
    if len(seen) != start[1] or snapshot() != start:
        raise Refused("board.incomplete_comments")
    return digest([entry, start, sorted(seen)])


def abandon(authority, forge, marker, *, publisher_stopped, evidence):
    return resolve_pending(
        authority,
        forge,
        marker,
        publisher_stopped=publisher_stopped,
        evidence=evidence,
        applied=False,
    )


def resolve_pending(authority, forge, marker, *, publisher_stopped, evidence, applied):
    if getattr(authority, "service_generation", None):
        raise Refused("board.operator_required")
    if (
        not publisher_stopped
        or not evidence.strip()
        or len(evidence) > 512
        or len(evidence.splitlines()) != 1
    ):
        raise Refused("board.shutdown_evidence_required")
    with publication_guard(authority, repair=True):
        pending = authority.provider_call("board.outstanding", {})
        if pending.exit_code:
            return pending
        item = pending.data.get("transition")
        if item and item["marker"] == marker:
            return repair(authority, forge, item, digest(evidence), applied)
        # A retry after a successful transition repair has no live lock.
        if applied or not any(
            entry["marker"] == marker for entry in pending.data["entries"]
        ):
            prior = authority.provider_call(
                "board.resolve_transition",
                {"marker": marker, "evidence": digest(evidence), "applied": applied},
            )
            if applied or prior.code != "board.not_pending":
                return prior
        repo = digest(forge.repo)
        proof = None
        for entry in pending.data["entries"]:
            if entry["marker"] == marker:
                if entry["repo"] != repo:
                    raise Refused("board.repository_mismatch")
                proof = observation(forge, authority.state, entry)
                break
        return authority.provider_call(
            "board.abandon",
            {
                "marker": marker,
                "repo": repo,
                "evidence": digest(evidence),
                "observation": proof,
            },
        )

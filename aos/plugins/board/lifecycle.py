"""Serialize issue creation and rotation. Retry by observing the exact public marker."""

from time import monotonic, sleep

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.registry import digest
from aos.core.types import Number
from aos.plugins import effects
from aos.plugins.controls import guard

from .body import PLAN, checked, sections, version
from .github import header, publication_guard, verify


class Change(Wire):
    repo: Name
    marker: Name
    fingerprint: Name
    previous: Number | None
    previous_version: Name | None


class Destination(Change):
    board: Number
    version: Name


class Transition(Wire):
    board: Number | None
    complete: bool


LOCK = "board-state/transition"


def transition_key(ctx):
    lock = ctx.get(LOCK)
    if not lock:
        return None
    if "edit" in lock:
        return "board-edit/" + lock["edit"]
    return "board-transition/" + lock["marker"]


def check_completion(ctx):
    # A verified missing close can leave a seat-bound reservation without
    # an in-flight effect. Only this logical director can finish the close.
    if ctx.get(LOCK):
        raise Refused("seat.board_transition_open")


def current(ctx, p):
    row = ctx.get("board-transition/" + p.marker)
    if row and row.get("absent"):
        raise Refused("board.intent_abandoned")
    if row and (
        row["sender"] != ctx.actor.seat
        or row["fingerprint"] != p.fingerprint
        or row["previous"] != p.previous
    ):
        raise Refused("board.intent_reused")
    return row


def begin(ctx, p):
    row = current(ctx, p)
    if row:
        return {"board": row["board"], "complete": row["complete"]}
    if ctx.get(LOCK) or ctx.scan("board-pending/"):
        raise Refused("board.reconcile_first")
    active = ctx.get("board-state/current")
    if active and (
        active["board"] != p.previous
        or active.get("version", p.previous_version) != p.previous_version
    ):
        raise Refused("board.unexpected_predecessor")
    token = effects.prepare(
        ctx,
        effects.Prepare(
            kind="post",
            target="board-rotation",
            revision=p.marker,
            fingerprint=p.fingerprint,
        ),
    )
    result = {"board": None, "complete": False}
    ctx.put(LOCK, {"marker": p.marker})
    ctx.put(
        "board-transition/" + p.marker,
        {
            **result,
            "previous": p.previous,
            "before": p.previous_version,
            "repo": p.repo,
            "sender": ctx.actor.seat,
            "fingerprint": p.fingerprint,
            "effect": token,
        },
    )
    return result


def update(ctx, p, *, complete):
    row = current(ctx, p)
    if not row or row["board"] not in (None, p.board) or p.previous == p.board:
        raise Refused("board.destination_mismatch")
    result = {"board": p.board, "complete": complete}
    if row["complete"]:
        return {**result, "complete": True}
    if ctx.get(LOCK) != {"marker": p.marker}:
        raise Refused("board.stale_transition")
    if not complete:
        guard(ctx, action="update")
        if row["board"]:
            if row["after"] != p.version:
                raise Refused("board.destination_mismatch")
            if not row.pop("retry_close", False):
                return result
            row["effect"] = effects.prepare(
                ctx,
                effects.Prepare(
                    kind="post",
                    target="board-archive",
                    revision=p.marker,
                    fingerprint=p.fingerprint,
                    issue=p.previous,
                ),
            )
        row["after"] = p.version
    else:
        if row.get("retry_close"):
            raise Refused("board.reconcile_closure")
        token = row["effect"]
        effects.reconcile(
            ctx,
            effects.Resolve(
                key=token["key"],
                attempt=token["attempt"],
                outcome="done",
                evidence=digest([p.board, p.previous, p.marker]),
            ),
        )
        ctx.put("board-state/current", {"board": p.board, "version": p.version})
        ctx.delete(LOCK)
    ctx.put("board-transition/" + p.marker, {**row, **result})
    return result


operations = tuple(
    Operation(
        "board." + name,
        params,
        fn,
        ("director",),
        "board.lifecycle." + name,
        Transition,
        internal=True,
        replay="resource",
    )
    for name, params, fn in (
        ("open", Change, begin),
        ("archive", Destination, lambda ctx, p: update(ctx, p, complete=False)),
        ("activate", Destination, lambda ctx, p: update(ctx, p, complete=True)),
    )
)


def rotate(authority, forge, previous, intent, title):
    """Pass the previous issue explicitly so a retry cannot rotate a second time."""
    with publication_guard(authority):
        return _rotate(authority, forge, previous, intent, title)


def _rotate(authority, forge, previous, intent, title):
    if (
        not intent.strip()
        or not title.strip()
        or len(title) > 200
        or len(title.splitlines()) != 1
    ):
        raise Refused("board.invalid_title_or_intent")
    state = authority.state
    endpoint = f"repos/{forge.repo}/issues"
    login = forge.api("user").get("login")
    if not login:
        raise Refused("board.author_required")
    marker = digest([state.fleet, state.epoch, authority.caller.seat, intent])
    stamp = f"<!-- aos board={state.fleet}:{marker} -->"
    text = (
        header(state)
        + "\n"
        + stamp
        + (f"\nPrevious board: #{previous}" if previous else "")
    )
    prior = None
    if previous:
        predecessor = forge.issue(previous)
        prior = checked(predecessor, state, forge.repo, previous)
        plan = sections(predecessor["body"])[1]
        if plan:
            text += f"\n\n{PLAN}\n\n{plan}"
    payload = {
        "repo": digest(forge.repo),
        "previous": previous,
        "previous_version": prior,
        "marker": marker,
        "fingerprint": digest([login, title, text, forge.repo, prior]),
    }

    def inspect(*, closing=False):
        issues = forge.api(endpoint + "?labels=active-board&state=open&per_page=3")
        if not isinstance(issues, list) or len(issues) > 2:
            raise Refused("board.ambiguous_active_issues")
        active = {}
        for row in issues:
            n = verify(row, state)
            if (
                n in active
                or (
                    row.get("state") != "open"
                    and not (closing and n == previous and row.get("state") == "closed")
                )
                or row.get("url", "").lower()
                != f"https://api.github.com/{endpoint}/{n}"
            ):
                raise Refused("board.unverified_destination")
            if n != previous and (
                row["body"] != text
                or row.get("title") != title
                or (row.get("user") or {}).get("login") != login
            ):
                raise Refused("board.unexpected_active_issue")
            active[n] = row
        return active

    def visible(new=None):
        # A label search may omit a new issue or include a just-closed
        # predecessor. Wait for positive evidence. Never repeat a write.
        deadline = monotonic() + 30
        for delay in (0, 0.5, 1, 2, 3, 5, 7, 10):
            if delay:
                if monotonic() + delay > deadline:
                    break
                sleep(delay)
            active = inspect(closing=new is not None)
            matches = set(active) - {previous}
            if len(matches) > 1 or (new and matches and matches != {new}):
                raise Refused("board.ambiguous_active_issues")
            if not matches:
                continue
            if new is None:
                return active
            if set(active) == {new}:
                if version(active[new]) != payload["version"]:
                    raise Refused("board.stale_board")
                return active
        raise Refused("board.reconcile_closure" if new else "board.reconcile_creation")

    active = inspect()
    if previous and previous not in active and not active:
        raise Refused("board.predecessor_required")
    started = authority.provider_call("board.open", payload)
    if started.exit_code or started.data["complete"]:
        return started
    if started.code == "committed" and not set(active) - {previous}:
        # Only the process that acquired the transition may create an issue.
        forge.api(endpoint, {"title": title, "body": text, "labels": ["active-board"]})
    active = visible()
    new = (set(active) - {previous}).pop()
    payload["board"] = new
    payload["version"] = version(active[new])
    if previous:
        if previous in active:
            if version(active[previous]) != prior:
                raise Refused("board.stale_board")
            permit = authority.provider_call("board.archive", payload)
            if permit.exit_code or permit.data["complete"]:
                return permit
            if permit.code != "committed":
                raise Refused("board.reconcile_closure")
            forge.api(f"{endpoint}/{previous}", {"state": "closed"}, method="PATCH")
        old = forge.issue(previous)
        if (
            checked(old, state, forge.repo, previous) != prior
            or old.get("state") != "closed"
        ):
            raise Refused("board.reconcile_closure")
    visible(new)
    return authority.provider_call("board.activate", payload)

"""Snapshot forge links before the fleet transaction and check reservations inside it."""

from aos_state import Refused


def snapshot(issues, prs):
    import board_core

    try:
        rows = board_core.open_prs()
    except board_core.Instrument as exc:
        raise ValueError("cannot verify open PR links") from exc
    return expand(rows, issues, prs)


def check_repository(data):
    """Refuse before any forge read when gh points at another repository than the fleet's."""
    import board_core

    try:
        if board_core.repo().lower() != data["repository"].lower():
            raise Refused("wrong repository")
    except board_core.Instrument as exc:
        raise ValueError(str(exc)) from exc


def snapshot_owned(issues, owned, new=()):
    """Like snapshot, for an owner's PRs. Owned PRs that merged or closed are returned as done, not refused (#298).

    Each PR missing from the open list must read MERGED or CLOSED on the forge. Any other answer keeps the refusal.
    The read is a snapshot: a CLOSED PR reopened before the lock leaves the reservation anyway, and its owner can
    bind it again.
    """
    import board_core

    try:
        rows = board_core.open_prs()
        repo = board_core.repo()
    except board_core.Instrument as exc:
        raise ValueError("cannot verify open PR links") from exc
    open_numbers = {r["number"] for r in rows}
    done = []
    for n in sorted(set(owned) - open_numbers - set(new)):
        try:
            row = board_core.gh_json("pr", "view", str(n), "--repo", repo, "--json", "number,state")
        except board_core.Instrument as exc:
            raise ValueError(f"cannot verify the state of PR {n}") from exc
        if not isinstance(row, dict) or row.get("number") != n or row.get("state") not in ("MERGED", "CLOSED"):
            raise Refused("missing open PR")
        done.append(n)
    live = [n for n in owned if n not in done]
    issues, by_pr = expand(rows, issues, [*live, *new])
    return issues, by_pr, done


def check_done(data, a, done):
    """Done PRs must still be on the assignment and out of landing before they leave the reservation."""
    if set(done) - set(a["prs"]):
        raise Refused("owner PRs changed: re-run")
    landing = data.get("landing", {})
    pending = {row.get("pr") for row in landing.get("queue", [])} | {(landing.get("lease") or {}).get("pr")}
    if pending.intersection(done):
        raise Refused("landing outstanding")


def expand(rows, issues, prs):
    by_pr = {r["number"]: r for r in rows}
    if set(prs) - by_pr.keys():
        raise Refused("missing open PR")
    linked = set(issues)
    for n in prs:
        linked.update(by_pr[n]["refs"])
    related = {r["number"] for r in rows if r["refs"] & linked}
    if related - set(prs):
        raise Refused("reconcile linked PRs " + ",".join(map(str, sorted(related - set(prs)))))
    return sorted(linked), by_pr


def bind(data, seat, pr, branch, issues, rows, done=()):
    from aos_binding import track
    import aos_mail_store
    from aos_scheduler import overlaps

    sid = seat["id"]
    a = data.get("assignments", {}).get(sid)
    if not a or a.get("frozen") or seat["skill"] != "pr-owner":
        raise Refused("active owner required")
    if rows[pr]["headRefName"] != branch or not branch or not rows[pr]["refs"].issuperset(issues):
        raise Refused("branch or issue links changed")
    if pr not in a["prs"] and not set(a["issues"]).intersection(rows[pr]["refs"]):
        raise Refused("unrelated PR")
    if data["roots"][a["root"]]["kind"] == "item" and rows[pr]["refs"] - set(data["roots"][a["root"]]["issues"]):
        raise Refused("outside root reservation")
    check_done(data, a, done)
    # A merged or closed PR leaves the reservation; its issues stay with the owner (#298).
    kept = set(a["prs"]) - set(done)
    work = dict(prs=sorted(kept | {pr}), issues=sorted(set(a["issues"]) | rows[pr]["refs"]))
    if any(overlaps(other, work) for key, other in data["assignments"].items() if key != sid):
        raise Refused("another assignment")
    if any(overlaps(other, work) for key, other in data["roots"].items() if key != a["root"]):
        raise Refused("another root")
    aos_mail_store.check_locked(data, seat, pr=pr, issues=work["issues"])
    a.update(work)
    root = data["roots"][a["root"]]
    if root["kind"] == "item":
        # The root may hold work beyond this owner: keep it, drop only the released PRs.
        root["prs"] = sorted((set(root["prs"]) - set(done)) | set(work["prs"]))
        root["issues"] = sorted(set(root["issues"]) | set(work["issues"]))
    track(seat, work["issues"], work["prs"])


def add_issues(data, actor, sid, issues, rows, prs, done=()):
    """A supervisor's scope ruling: add issues to its owner's reservation so the owner can claim them.

    `rows` and `prs` come from the forge snapshot taken before the lock: `prs` is the owner's PR set it checked.
    """
    from aos_binding import check_legacy_pause, track
    from aos_inbox import descendants
    import aos_mail_store
    from aos_scheduler import overlaps

    seat = data["seats"].get(sid)
    a = data.get("assignments", {}).get(sid)
    if not seat or seat["skill"] != "pr-owner" or not a or seat["status"] not in ("assigned", "active"):
        raise Refused("active owner required")
    if seat["parent"] != actor["id"]:
        raise Refused("only the owner's supervisor can add issues")
    if a.get("frozen"):
        raise Refused("owner needs reconciliation")
    if a["terminal"] == "review":
        raise Refused("review only")
    if sorted(set(a["prs"]) - set(done)) != sorted(prs) or set(prs) - rows.keys():
        raise Refused("owner PRs changed: re-run")
    check_done(data, a, done)
    new = sorted(set(issues) - set(a["issues"]))
    if not new:
        return []
    work = dict(prs=[], issues=new)
    if any(overlaps(other, work) for key, other in data["assignments"].items() if key != sid):
        raise Refused("another assignment")
    if any(overlaps(other, work) for key, other in data.get("roots", {}).items() if key != a["root"]):
        raise Refused("another root")
    full = sorted(set(a["issues"]) | set(new))
    check_legacy_pause(actor)
    aos_mail_store.check_locked(data, actor, issues=full)
    for pr in a["prs"] or [None]:
        aos_mail_store.check_locked(data, seat, pr=pr, issues=full)
    a["issues"] = full
    root = data["roots"][a["root"]]
    if root["kind"] == "item":
        root["issues"] = sorted(set(root["issues"]) | set(full))
    # Live children track the new issues too, so a hold on one applies to their writes.
    for child in descendants(data["seats"], sid):
        if data["seats"][child].get("status") in ("assigned", "active"):
            track(data["seats"][child], new, [])
    return new

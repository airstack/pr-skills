"""Snapshot forge links before the fleet transaction and check reservations inside it."""

from aos_state import Refused


def snapshot(issues, prs):
    import board_core

    try:
        rows = board_core.open_prs()
    except board_core.Instrument as exc:
        raise ValueError("cannot verify open PR links") from exc
    return expand(rows, issues, prs)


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


def bind(data, seat, pr, branch, issues, rows):
    from aos_binding import track
    import aos_mail_store
    from aos_scheduler import overlaps

    sid = seat["id"]
    a = data.get("assignments", {}).get(sid)
    import aos_handoff

    if not a or aos_handoff.frozen(data, sid) or seat["skill"] != "pr-owner":
        raise Refused("active owner required")
    if rows[pr]["headRefName"] != branch or not branch or not rows[pr]["refs"].issuperset(issues):
        raise Refused("branch or issue links changed")
    if pr not in a["prs"] and not set(a["issues"]).intersection(rows[pr]["refs"]):
        raise Refused("unrelated PR")
    if data["roots"][a["root"]]["kind"] == "item" and rows[pr]["refs"] - set(data["roots"][a["root"]]["issues"]):
        raise Refused("outside root reservation")
    work = dict(prs=sorted(set(a["prs"] + [pr])), issues=sorted(set(a["issues"]) | rows[pr]["refs"]))
    if any(overlaps(other, work) for key, other in data["assignments"].items() if key != sid):
        raise Refused("another assignment")
    if any(overlaps(other, work) for key, other in data["roots"].items() if key != a["root"]):
        raise Refused("another root")
    aos_mail_store.check_locked(data, seat, pr=pr, issues=work["issues"])
    a.update(work)
    if data["roots"][a["root"]]["kind"] == "item":
        data["roots"][a["root"]].update(work)
    track(seat, work["issues"], work["prs"])

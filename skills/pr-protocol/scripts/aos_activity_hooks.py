"""Internal capture points for committed fleet transitions and verified forge acts (#104).

Shell callers verify the external result before invoking this bridge. Only structured references
cross it. Never retry or change the outcome of an external action if an observation is lost.
"""

import os
import sys

import aos_state as state

BOARD_ACTS = {"director-claim", "register", "directive", "lane-report", "design-done", "stand-down"}


def lifecycle(data):
    # Execution order matters when a continuation closes one run and starts its successor.
    for seat in data["seats"].values():
        for run in seat["executions"]:
            for kind in ("started", "ended"):
                if run.get(kind):
                    yield (seat["id"], run["id"], kind), seat, run


def snapshot(data):
    return {identity for identity, _, _ in lifecycle(data)}


def transitions(data, before):
    """Called after fleet.json was saved, still under its lock. Ends belong to the run that ended."""
    import aos_activity

    for identity, seat, run in lifecycle(data):
        if identity in before:
            continue
        _, execution, kind = identity
        work = {k: n for k, n in seat.get("scope", {}).items() if k in ("pr", "issue", "board")}
        aos_activity.record(data, seat, run, kind, f"{kind}:{execution}", time=run[kind], **work)


def tag(number, action, comment, head, related, lane):
    fields = dict(action=action, comment=int(comment))
    if head:
        fields["head"] = head
    if action in BOARD_ACTS:
        fields["board"] = number
        if lane:
            fields["target_lane"] = lane
    elif action == "issue-claim":
        fields.update(issue=number, pr=int(related))
    else:
        fields["pr"] = number
    return f"tag:{int(comment)}", fields


def forge(repo, kind, number, *args):
    if channel := state.aos_env.shadow():
        channel.verified(kind, number, *args)
    if not os.environ.get("AOS_EXECUTION"):
        return
    file = state.path()
    if not file.is_file() or not state.read().get("activity"):
        return
    import aos_activity
    import aos_binding
    import aos_seatrec

    with aos_seatrec.locked(file):
        data = state.read()
        if not aos_activity.enabled(data):
            return
        try:
            if repo.casefold() != data["repository"].casefold():
                raise state.Refused("wrong repository")
            seat, run = aos_binding.resolve(data, write=True)
            if kind == "tag":
                key, fields = tag(int(number), *args)
            elif kind == "landing":
                sha, head = args
                key, fields = f"landing:{int(number)}:{sha}", dict(pr=int(number), head=head, sha=sha)
            else:
                raise ValueError
            aos_activity.record(data, seat, run, kind, key, **fields)
        except Exception:
            aos_activity.missed(data)


if __name__ == "__main__":
    try:
        forge(*sys.argv[1:])
    except Exception:
        print("activity: missed verified forge observation", file=sys.stderr)

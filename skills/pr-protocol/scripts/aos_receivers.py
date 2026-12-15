"""Read-only receiver triage. No routing identifiers leave this module (#192)."""

from collections import Counter
import json
import subprocess

import aos_state as state
from aos_binding import active, resolve
from aos_mail_store import targets

PAGE = 10


def address(seat):
    run = active(seat)
    if not run or seat["status"] != "active":
        return None
    if run.get("thread"):
        # Different sessions on one T3 thread can still compete for delivery.
        return ("thread", run["thread"], run.get("subagent") or "")
    if run.get("session"):
        return ("session", run.get("harness"), run["session"], run.get("subagent") or "")
    return None


def routes(seats):
    addresses = {s["id"]: address(s) for s in seats.values()}
    counts = Counter(addresses.values())
    return {
        sid: ("missing" if not key else "unique" if counts[key] == 1 else "ambiguous") for sid, key in addresses.items()
    }


def pr_state(repository, number):
    try:
        result = subprocess.run(
            ["gh", "pr", "view", str(number), "--repo", repository, "--json", "number,state"],
            capture_output=True,
            timeout=5,
            check=True,
        )
        row = json.loads(result.stdout)
        if isinstance(row, dict) and row.get("number") == number and row.get("state") in ("OPEN", "CLOSED", "MERGED"):
            return row["state"]
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return "UNKNOWN"


def inventory(args):
    from aos_inbox import descendants

    data = state.read()
    actor, _ = resolve(data, write=True)
    seats = data["seats"]
    if actor["skill"] == "pr-director":
        visible = set(seats)
    elif actor["skill"] == "pr-coordinator" or not actor.get("parent"):
        visible = descendants(seats, actor["id"])
    else:
        raise state.Refused("not a supervisor")
    if args.seat:
        if args.seat not in visible:
            raise state.Refused("outside supervision")
        visible = {args.seat}
    counts = Counter(seats[s]["status"] for s in visible)
    ids = sorted(visible)
    if args.after:
        if args.after not in visible:
            raise state.Refused("invalid inventory cursor")
        ids = ids[ids.index(args.after) + 1 :]
    routing = routes(seats)
    states = {}
    lines = [f"RECEIVERS|active={counts['active']}|assigned={counts['assigned']}|completed={counts['completed']}"]
    for sid in ids[:PAGE]:
        seat = seats[sid]
        status = seat["status"]
        run = active(seat) or {}
        prs = targets(seat, "pr")
        work = "issue-only" if targets(seat, "issue") else "missing"
        if status == "completed":
            work = "ended"
        elif seat["skill"] == "pr-director" or (
            seat["skill"] == "pr-coordinator" and seat["mode"] in ("board", "fleet")
        ):
            work = "supervisor"
        elif prs:
            work = "no-open-pr"
            for n in sorted(prs):
                if n not in states:
                    if len(states) >= PAGE:
                        work = "unknown"
                        break
                    states[n] = pr_state(data["repository"], n)
                if states[n] == "OPEN":
                    work = "open"
                    break
                if states[n] == "UNKNOWN":
                    work = "unknown"
        candidate = routing[sid] == "unique" and work in ("supervisor", "open")
        lines.append(
            f"RECEIVER|{sid}|{status}|{seat['skill']}|lane={seat.get('lane') or '-'}"
            f"|execution={run.get('id', '-')}|route={routing[sid]}|work={work}"
            f"|next={'verify' if candidate else 'pending' if status != 'completed' else 'none'}"
        )
    if len(ids) > PAGE:
        lines.append("MORE|--after " + ids[PAGE - 1])
    print("\n".join(lines))

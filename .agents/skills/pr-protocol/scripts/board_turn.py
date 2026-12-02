"""board_turn.py — `board.py merge-turn`: one merger at a time across lanes.

`board.py` keeps the verb's name and its exit-code contract; this module holds
the turn file, the queue and the take, wait and release logic.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from board_core import (  # noqa: E402 — after the path insert: -I and -P drop the script directory
    gh_json,
    home,
    iso,
    locked,
    minutes_since,
    now,
    parse_iso,
    queue_lines,
    read_queue,
    read_turn,
    save_queue,
    turn_line,
    write_atomic,
)


def turn_landed_m(cur: dict) -> int | None:
    """Minutes since the last of the turn's PRs merged or closed, or None while
    one is still open (or the turn names none). The holder's thread may have
    settled on that merge and taken its release with it."""
    prs = cur.get("prs") or []
    if not prs:
        return None
    newest = None
    for n in prs:
        row = gh_json("pr", "view", str(n), "--json", "state,closedAt")
        if row.get("state") == "OPEN":
            return None
        # A merge sets closedAt too. No time on a closed PR: count it as just now.
        at = parse_iso(row["closedAt"]) if row.get("closedAt") else now()
        newest = at if newest is None or at > newest else newest
    return int((now() - newest).total_seconds() // 60)


def turn_free(cur: dict | None) -> bool:
    """A held turn frees when it is stale, or AOS_MERGE_TURN_GRACE_M minutes
    after the last PR it names merged or closed, with no renewal in that time.
    The grace runs from the last merge, never from the last renewal: a land
    slower than the grace (a bring-forward, a gate) leaves the merger a full
    grace after it to renew with its next PR. A dead holder's turn still frees
    in minutes, not at the stale timeout. A turn passed to the queue's head
    frees AOS_MERGE_TURN_TAKE_M minutes after the pass when the head never
    took it, so a dead head holds the other lanes minutes, not the stale
    timeout. The head's take renews the turn, which clears the mark."""
    if not cur:
        return True
    age = minutes_since(cur["at"])
    if age >= int(os.environ.get("AOS_MERGE_TURN_M", "120")):
        return True
    if cur.get("passed") and age >= int(os.environ.get("AOS_MERGE_TURN_TAKE_M", "10")):
        return True
    grace = int(os.environ.get("AOS_MERGE_TURN_GRACE_M", "15"))
    if age < grace:
        return False
    landed = turn_landed_m(cur)
    return landed is not None and landed >= grace


def write_turn(lane: str, agent: str, thread: str, prs: list[int], passed: bool = False) -> None:
    """`passed` marks a turn handed to the queue's head and not yet taken. A
    seat on an older board.py ignores the key; its renewal drops it."""
    turn = {"lane": lane, "agent": agent, "thread": thread, "prs": prs, "at": iso(now())}
    if passed:
        turn["passed"] = True
    write_atomic(home() / "board" / "merge-turn.json", json.dumps(turn))


def pass_turn(queue: list[dict]) -> str:
    """The turn is free: hand it to the request at the head of the queue. The
    head's next take (or wait poll) finds its own lane holding the turn and
    renews it. Returns the lane it went to, or "" when nobody waits."""
    path = home() / "board" / "merge-turn.json"
    if not queue:
        path.unlink(missing_ok=True)
        return ""
    head = queue.pop(0)
    write_turn(head["lane"], head["agent"], head.get("thread", ""), head.get("prs", []), passed=True)
    save_queue(queue)
    return head["lane"]


def _p0_slot(queue: list[dict]) -> int:
    """Where a main-red fix joins: after every flagged request, before every
    other one. Flagged requests keep first come first served among themselves."""
    return next((i for i, r in enumerate(queue) if not r.get("p0")), len(queue))


def enqueue(queue: list[dict], lane: str, me: str, prs: list[int], p0: bool = False) -> int:
    """Record a lane's request once: a repeat keeps its place, refreshes its
    time and adds its PRs. A request flagged `p0` (a main-red fix, #29) goes
    ahead of every unflagged one; a repeat that adds the flag moves up there.
    The flag never comes off on a repeat. Returns the 1-based position."""
    req = next((r for r in queue if r["lane"] == lane), None)
    if req is None:
        req = {"lane": lane, "prs": prs}
        queue.insert(_p0_slot(queue) if p0 else len(queue), req)
    elif p0 and not req.get("p0"):
        queue.remove(req)
        queue.insert(_p0_slot(queue), req)
    req.update(
        agent=me,
        thread=os.environ.get("T3CODE_THREAD_ID", ""),
        at=iso(now()),
        prs=sorted(set(req.get("prs", [])) | set(prs)),
    )
    if p0:
        req["p0"] = True
    save_queue(queue)
    return queue.index(req) + 1


def settle() -> tuple[dict | None, list[dict], bool]:
    """Read the turn and the live queue; pass a free turn to the queue's head.
    Returns the turn, the queue, and whether the turn is free to take."""
    cur, queue = read_turn(), read_queue()
    free = turn_free(cur)
    if cur and free and queue:
        pass_turn(queue)
        cur, queue, free = read_turn(), read_queue(), False
    return cur, queue, free


def take_turn(args) -> tuple[int, str]:
    me = os.environ.get("AOS_AGENT", "unknown")
    prs = [int(x) for x in (args.prs or "").split(",") if x.strip().isdigit()]
    cur, queue, free = settle()
    if args.renew and not (cur and not free and cur["lane"] == args.lane):
        # A merger's renew between PRs: its lane no longer holds the turn.
        # Never take or queue in the merger's name; the merger stops.
        held = f"lane={cur['lane']}" if cur and not free else "free"
        return 1, f"MERGE-TURN|lost|lane={args.lane}|now={held}"
    if cur and not free and cur["lane"] == args.lane:
        # A renewal by lane, whatever the signature: the merger renews its
        # coordinator's turn. Its PRs join the list, so the turn never frees
        # while its holder has PRs left to land.
        merged = sorted(set(cur.get("prs", [])) | set(prs))
        write_turn(cur["lane"], cur["agent"], cur.get("thread", ""), merged)
        return 0, f"MERGE-TURN|taken|lane={args.lane}"
    p0 = bool(getattr(args, "main_red_fix", False))
    if cur and not free:
        pos = enqueue(queue, args.lane, me, prs, p0)
        return 1, (
            f"MERGE-TURN|busy|lane={cur['lane']}|agent={cur['agent']}|age_m={minutes_since(cur['at'])}|queued={pos}"
        )
    if queue:
        # A free turn with lanes waiting goes to the queue's head. Joining
        # first lets a main-red fix become the head ahead of unflagged lanes.
        pos = enqueue(queue, args.lane, me, prs, p0)
        if queue[0]["lane"] != args.lane:
            return 1, f"MERGE-TURN|queued|head={queue[0]['lane']}|queued={pos}"
        prs = queue.pop(0).get("prs", prs)
        save_queue(queue)
    write_turn(args.lane, me, os.environ.get("T3CODE_THREAD_ID", ""), prs)
    return 0, f"MERGE-TURN|taken|lane={args.lane}"


def merge_turn(args) -> int:
    """One merger at a time across lanes: two mergers racing bring-forwards
    on one main is what pr-merger's one-merger rule exists to stop. The turn
    belongs to its lane: any seat of that lane renews it (the merger, between
    PRs), only its taker or the director releases it. Other lanes queue,
    first come first served, and a freed turn passes to the queue's head. A
    request with --main-red-fix queues ahead of every unflagged one: a red
    main blocks every lane, and the lane holding the fix should not wait on
    them. It never takes a held turn from its holder."""
    if args.op == "show":
        with locked():
            cur = read_turn()
            # `free=` is turn_free's answer (stale, the grace after the last
            # land, or a passed turn never taken): pr-merge-land.sh with no
            # --lane goes on only on `free` or `free=yes`, and only when no
            # MERGE-QUEUE|<n> line follows (show never settles, #4107).
            print(turn_line(cur) + (f"|free={'yes' if turn_free(cur) else 'no'}" if cur else ""))
            for line in queue_lines(read_queue()):
                print(line)
        return 0
    if args.op in ("take", "wait") and not args.lane:
        print("REFUSED|merge-turn take and wait need --lane")
        return 2
    if args.op == "take":
        with locked():
            rc, line = take_turn(args)
        print(line)
        return rc
    if args.op == "wait":
        # Wall-clock time, never now(): a wait measures real minutes.
        deadline = time.monotonic() + 60 * args.timeout_m
        while True:
            with locked():
                rc, line = take_turn(args)
            if rc == 0 or time.monotonic() >= deadline:
                print(line if rc == 0 else f"MERGE-TURN|timeout|{line}")
                return rc
            time.sleep(int(os.environ.get("AOS_MERGE_WAIT_POLL_S", "60")))
    with locked():
        # No settle here: a forced release frees the turn it names, never the
        # head's freshly passed one.
        cur, queue = read_turn(), read_queue()
        if not cur:
            print("MERGE-TURN|free")
            return 0
        if cur["agent"] != os.environ.get("AOS_AGENT", "unknown") and not args.force:
            print(f"MERGE-TURN|not-yours|agent={cur['agent']}")
            return 1
        to = pass_turn(queue)
        print(f"MERGE-TURN|released|lane={cur['lane']}" + (f"|to={to}" if to else ""))
        return 0


def add_parser(sub) -> None:
    s = sub.add_parser("merge-turn")
    s.add_argument("op", choices=["take", "wait", "release", "show"])
    s.add_argument("--lane")
    s.add_argument("--prs", help="comma-joined PR numbers this turn lands")
    s.add_argument("--force", action="store_true", help="release another seat's turn (a dead holder)")
    s.add_argument(
        "--renew",
        action="store_true",
        help="take: renew only; MERGE-TURN|lost when the lane no longer holds the turn (the merger)",
    )
    s.add_argument("--timeout-m", type=float, default=180, help="wait: give up after this many minutes")
    s.add_argument(
        "--main-red-fix",
        action="store_true",
        help="take/wait: this batch fixes a red main; queue ahead of every request without the flag",
    )

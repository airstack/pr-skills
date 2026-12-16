"""Watch sources. Local reads are complete snapshots. Forge reads are bounded pages with durable cursors.

Every function here is read-only. The collector publishes the results under the fleet lock.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field

import aos_binding as binding
import aos_watch_store as store

PAGE = 100
PAGES = 4
BOARD_LABEL = "active-board"
LIVE = ("assigned", "active")


class SourceError(Exception):
    """A failed read. `size` holds the bytes the failed request returned. `partial` holds the pages a pass
    finished before the failure, with the cursor that covers them."""

    def __init__(self, detail, retry_after=None, size=0):
        super().__init__(detail)
        self.retry_after = retry_after
        self.size = size
        self.partial = None


@dataclass
class Response:
    status: int
    headers: dict
    body: object
    size: int


# --- the forge adapter ----------------------------------------------------


def parse_include(text: str) -> tuple[int, dict, str]:
    """Split `gh api --include` output into status, lower-case headers and body."""
    head, sep, body = text.replace("\r\n", "\n").partition("\n\n")
    lines = head.split("\n")
    m = re.match(r"HTTP/[\d.]+ (\d{3})", lines[0]) if lines else None
    if not m or not sep:
        raise SourceError("unreadable forge response")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return int(m[1]), headers, body


def retry_after(status, headers, body=None) -> float | None:
    if "retry-after" in headers:
        try:
            return max(0.0, float(headers["retry-after"]))
        except ValueError:
            return 60.0
    if status in (403, 429) and headers.get("x-ratelimit-remaining") == "0":
        return 60.0
    if status == 429:
        return 60.0
    if isinstance(body, dict) and any(
        isinstance(e, dict) and e.get("type") == "RATE_LIMITED" for e in body.get("errors") or ()
    ):
        return 60.0
    return None


class GhForge:
    """Existing read-only `gh api` queries, one request per call. No pagination flags."""

    def __init__(self, repository, run=subprocess.run, timeout=30):
        self.repository = repository
        self.run = run
        self.timeout = timeout

    def _call(self, args, partial=False) -> Response:
        try:
            proc = self.run(["gh", "api", "--include", *args], capture_output=True, text=True, timeout=self.timeout)
        except FileNotFoundError as exc:
            raise SourceError("gh not found") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise SourceError(f"{type(exc).__name__}") from exc
        try:
            return self._answer(proc, partial)
        except SourceError as exc:
            exc.size = len((proc.stdout or "").encode())
            raise

    def _answer(self, proc, partial) -> Response:
        status, headers, text = parse_include(proc.stdout or "")
        try:
            body = json.loads(text) if text.strip() else None
        except ValueError:
            body = None
        wait = retry_after(status, headers, body)
        if wait is not None:
            raise SourceError(f"rate limited|status={status}", wait)
        # `gh api graphql` exits 1 on a 200 answer that carries errors. The caller judges those errors.
        errors = partial and status == 200 and isinstance(body, dict) and bool(body.get("errors"))
        if (proc.returncode != 0 and not errors) or status >= 300 or body is None:
            raise SourceError(f"status={status}|exit={proc.returncode}")
        return Response(status, headers, body, len(text.encode()))

    def rest(self, path: str) -> Response:
        return self._call([path])

    def graphql(self, query: str, variables: dict) -> Response:
        """A partial answer is kept only when every error names one aliased PR. Its PRs then read as missing."""
        args = ["graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            args += ["-f", f"{k}={v}"]
        response = self._call(args, partial=True)
        body = response.body
        if not isinstance(body, dict) or not isinstance(body.get("data"), dict):
            raise SourceError("graphql errors", size=response.size)
        for e in body.get("errors") or ():
            path = e.get("path") if isinstance(e, dict) else None
            if not (isinstance(path, list) and len(path) >= 2 and path[0] == "repository" and str(path[1])[:1] == "p"):
                raise SourceError("graphql errors", size=response.size)
            alias = path[1]
            if isinstance(body["data"].get("repository"), dict):
                body["data"]["repository"][alias] = None
        return response


# --- local snapshot -------------------------------------------------------


def live(seat) -> bool:
    return seat.get("status") in LIVE


def owner_of(data, pr):
    owners = [sid for sid, a in data.get("assignments", {}).items() if pr in a.get("prs", ())]
    return owners[0] if len(owners) == 1 else None


def outstanding_prs(data) -> list[int]:
    prs = set()
    for a in data.get("assignments", {}).values():
        prs.update(a.get("prs", ()))
    landing = data.get("landing", {})
    prs.update(row["pr"] for row in landing.get("queue", ()))
    lease = landing.get("lease") or {}
    if lease.get("pr"):
        prs.add(lease["pr"])
    return sorted(n for n in prs if type(n) is int and n > 0)


def grant(data):
    """The current merger and its PR, or (None, None)."""
    lease = data.get("landing", {}).get("lease") or {}
    if lease.get("phase") in ("active", "launching", "stopping") and lease.get("merger"):
        seat = data["seats"].get(lease["merger"])
        if seat and live(seat):
            return lease["merger"], lease.get("pr")
    return None, None


@dataclass
class Snapshot:
    desired: dict = field(default_factory=dict)  # source -> rows (seat, subject, revision, code, class)
    progress: dict = field(default_factory=dict)  # seat -> list of progress facts
    paused: set = field(default_factory=set)  # seats under a pause
    fleet_paused: bool = False
    blocked: set = field(default_factory=set)  # seats with explicitly blocked work
    held: set = field(default_factory=set)  # (scope, target, slot) for holds

    def add(self, source, seat, subject, revision, code, cls="normal"):
        self.desired.setdefault(source, []).append((seat, subject, revision, code, cls))

    def fact(self, seat, *value):
        self.progress.setdefault(seat, []).append(value)


def messages(data, inbox_db, seat):
    """Inbox and control reasons of one live seat: (source, seat, subject, revision, code, class)."""
    import aos_inbox

    # A seat between executions keeps its pending messages.
    box = aos_inbox.Inbox(data, inbox_db, seat, binding.active(seat) or {"id": "-"})
    for row in box.messages(seat):
        source = "control" if row["op"] == "control" else "inbox"
        subject = f"{row['scope']}:{row['target']}:{row['slot'] or '-'}" if row["slot"] else f"msg:{row['id']}"
        yield source, seat["id"], subject, str(row["id"]), source, source if source == "control" else "normal"


def local(data, inbox_db, now=None, prs=None) -> Snapshot:
    """Read control, inbox, classification, decision, effect and landing state. No network.
    `prs` holds the last good forge evidence by PR number. It can only withhold a stale review or enqueue."""
    import aos_mail_store as mail

    now = time.time() if now is None else now
    prs = prs or {}
    snap = Snapshot()
    seats = data["seats"]
    controls = []
    if inbox_db is not None:
        controls = list(
            inbox_db.execute(
                "SELECT id,scope,target,slot FROM current CROSS JOIN message USING(id)"
                " WHERE persistent=1 AND op='control' ORDER BY id"
            )
        )
    legacy = binding.legacy_paused()
    snap.fleet_paused = legacy or any(r["scope"] == "fleet" and r["slot"] == "pause" for r in controls)
    for seat in seats.values():
        if not live(seat):
            continue
        member = mail.membership(seat)
        if any(r["slot"] == "pause" and (r["scope"], r["target"]) in member for r in controls) or (
            legacy and (seat.get("lane") or seat["skill"] == "pr-director")
        ):
            snap.paused.add(seat["id"])
    snap.held = {(r["scope"], r["target"], r["slot"]) for r in controls if r["slot"].startswith("hold.")}

    # Inbox and controls: opaque message IDs only. Never another seat's text.
    if inbox_db is not None:
        for seat in seats.values():
            if live(seat):
                for row in messages(data, inbox_db, seat):
                    snap.add(*row)

    # Reviews: a complete, verified reader set at the current head, even with unchanged PR state.
    for key, plan in data.get("reviews", {}).items():
        owner = plan.get("owner")
        if owner not in seats or not live(seats[owner]):
            continue
        results = plan.get("results", {})
        snap.fact(
            owner, "review", key, sorted((sid, r.get("verdict"), r.get("execution")) for sid, r in results.items())
        )
        outcome = review_outcome(data, key, plan, prs)
        if outcome:
            snap.add("review", owner, f"pr:{key}", outcome[1], outcome[0])

    # Classification: the material revision for the PR's owner. Identical retries collapse.
    for key, ruling in data.get("classifications", {}).items():
        owner = owner_of(data, int(key)) if str(key).isdigit() else None
        if owner and live(seats[owner]):
            revision = store.digest(
                ruling.get("revision"),
                ruling.get("level"),
                ruling.get("owner"),
                ruling.get("reads"),
                ruling.get("cold"),
            )
            snap.add("classification", owner, f"pr:{key}", revision, "classification")

    # Decisions: the current transition to the waiting participant.
    routes = None
    for did, row in data.get("decisions", {}).items():
        status = row.get("status")
        # Expiry changes who can act. Only the decision command can update the ledger.
        if status == "pending" and now is not None and row.get("deadline") is not None and now >= row["deadline"]:
            status = "expired"
        if status == "pending":
            if routes is None:
                import aos_receivers

                routes = aos_receivers.routes(seats)
            if not decision_current(data, row, routes):
                status = "stale"  # No reply can arrive. The requester refreshes or escalates now.
        target = {
            "stale": row.get("requester"),
            "expired": row.get("requester"),
            "pending": row.get("recipient"),
            "answered": row.get("requester"),
            "abstained": row.get("requester"),
            "escalated": (seats.get(row.get("requester")) or {}).get("parent"),
        }.get(status)
        for sid in (row.get("requester"), row.get("owner")):
            if sid in seats:
                snap.fact(sid, "decision", did, row.get("status"))
        if status == "pending" and row.get("requester") in seats:
            snap.blocked.add(row["requester"])
        if target in seats and live(seats[target]):
            snap.add("decision", target, f"decision:{did}", store.digest(status, row.get("response")), status)

    # Effects: completed effects count as progress for the seat.
    for key, row in data.get("effects", {}).items():
        if row.get("state") == "done" and row.get("seat") in seats:
            snap.fact(row["seat"], "effect", key)

    # Landing: offers to roots, grant hints to the running merger, missing enqueues to owners.
    landing = data.get("landing", {})
    lease = landing.get("lease") or {}
    if lease.get("phase") == "offered":
        target, revision, code = offer_target(data, lease, now)
        if target:
            snap.add("landing", target, "offer", revision, code)
    merger, granted = grant(data)
    if merger:
        for row in landing.get("queue", ()):
            if row["pr"] == granted:
                snap.add(
                    "landing",
                    merger,
                    f"grant:{granted}",
                    store.digest(lease.get("generation"), row.get("head")),
                    "queue",
                )
    queued = {(row["owner"], row["pr"]): row.get("head") for row in landing.get("queue", ())}
    for owner, a in data.get("assignments", {}).items():
        if a.get("frozen"):
            snap.blocked.add(owner)
        if a.get("terminal") != "land" or owner not in seats or not live(seats[owner]) or a.get("frozen"):
            continue
        for pr in a.get("prs", ()):
            plan = data.get("reviews", {}).get(str(pr))
            if not plan or plan.get("owner") != owner or lease.get("pr") == pr:
                continue
            if queued.get((owner, pr), object()) == plan.get("head"):
                continue
            outcome = review_outcome(data, str(pr), plan, prs)
            if outcome and outcome[0] == "signoff":
                snap.add("landing", owner, f"enqueue:{pr}", store.digest(plan.get("id"), plan.get("head")), "enqueue")

    # Completed children count as progress for their parent.
    for seat in seats.values():
        if seat.get("status") == "completed" and seat.get("parent") in seats:
            snap.fact(seat["parent"], "completed", seat["id"])
    return snap


def decision_current(data, row, routes) -> bool:
    """A pending request can still get its reply: the receiver runs the recorded execution on a unique route and
    the subject is still in the owner's assignment. The same checks as the decision command, which refuses a
    reply otherwise. A handoff freeze only delays the reply, so it keeps the request current."""
    seats = data["seats"]
    work = data.get("assignments", {}).get(row.get("owner")) or {}
    if row.get("scope") not in ("pr", "issue") or row.get("number") not in work.get(row["scope"] + "s", ()):
        return False
    target = seats.get(row.get("recipient"))
    if not target or not live(target) or routes.get(target["id"]) != "unique":
        return False
    owner = seats.get(row.get("owner"))
    if not owner or target["skill"] != "pr-ruler" or target["scope"].get(row["scope"]) != row["number"]:
        return False
    authority = (owner["id"], owner["parent"], work.get("root"))
    if not row.get("requester") or row["requester"] not in authority or target["parent"] not in authority:
        return False
    run = binding.active(target)
    return bool(run) and run["id"] == row.get("execution")


# --- review and landing evidence -----------------------------------------

VERDICTS = ("LGTM", "NON-BLOCKING", "BLOCKS")


def review_outcome(data, key, plan, prs=None):
    """("signoff" or "blocks", revision) for a complete and verified reader set at the current head, else None.

    The same roster rule as `aos review verdict`: a blocking regular reader ends the round before the cold pass.
    Check the owner, assignment, classification revision, reader roles, executions and package proof.
    Never call the forge. Withhold the reason when the last good forge head differs or the PR is not open."""
    if not str(key).isdigit():
        return None
    pr = int(key)
    seats = data["seats"]
    owner = plan.get("owner")
    work = data.get("assignments", {}).get(owner) or {}
    if owner_of(data, pr) != owner or work.get("frozen") or not plan.get("policy"):
        return None
    if "issues" in plan and plan["issues"] != work.get("issues"):
        return None
    readers, cold = list(plan.get("readers") or ()), list(plan.get("cold") or ())
    results = plan.get("results") or {}
    blocked = any((results.get(sid) or {}).get("verdict") == "BLOCKS" for sid in readers)
    roster = readers + ([] if blocked else cold)
    minimum = plan.get("minimum") or {}
    if not roster or len(set(roster)) != len(roster) or set(results) != set(roster):
        return None
    if len(readers) < minimum.get("reads", 0) or len(cold) < minimum.get("cold", 0):
        return None
    for sid, result in results.items():
        expected = plan.get("coldPackage") if sid in cold else plan.get("package")
        if (
            not isinstance(result, dict)
            or result.get("plan") != plan.get("id")
            or result.get("package") != expected
            or result.get("verdict") not in VERDICTS
        ):
            return None
        seat = seats.get(sid) or {}
        if seat.get("skill") != "pr-reviewer" or seat.get("parent") != owner:
            return None
        if not any(run.get("id") == result.get("execution") for run in seat.get("executions", ())):
            return None
    ruling = data.get("classifications", {}).get(str(key))
    if ruling and (ruling.get("revision") != plan.get("revision") or ruling.get("owner") != owner):
        return None  # A stale classification needs a new ruling, not a signoff.
    ev = (prs or {}).get(str(key)) or {}
    if (ev.get("head") and ev["head"] != plan.get("head")) or ev.get("state") not in (None, "OPEN"):
        return None
    word = max((r["verdict"] for r in results.values()), key=VERDICTS.index)
    verdicts = sorted((sid, r["verdict"], r["execution"]) for sid, r in results.items())
    revision = store.digest(plan.get("id"), plan.get("head"), verdicts)
    return ("blocks" if word == "BLOCKS" else "signoff"), revision


def offer_target(data, lease, now):
    """(seat, revision, code) for an offered lease. A live offer goes to its root. An expired offer goes once
    to the root that can advance the queue: the next eligible other root, else the offered root."""
    from board_landing import receiver

    landing = data.get("landing", {})
    generation = str(lease.get("generation"))
    root = lease.get("root")
    current = receiver(data, root)
    until = lease.get("until")
    stale = not current or lease.get("receiver", current) != current
    if not stale and (type(until) not in (int, float) or now < until):
        return root, generation, "offer"
    reason = "stale" if stale else "expired"
    skipped = set(landing.get("skipped", ()))
    for row in landing.get("queue", ()):
        other = row.get("root")
        if other != root and receiver(data, other) and other not in skipped and not row.get("after"):
            return other, f"{generation}:{reason}", f"offer-{reason}"
    if current:
        return root, f"{generation}:{reason}", f"offer-{reason}"
    return None, None, None


# --- forge: tagged comments -----------------------------------------------

TAG = re.compile(r"^[ \t]*<!-- @aos action=(\S+) ([^\r\n]*?)-->", re.M)
PREVIOUS = re.compile(r"^Previous board: #(\d+)", re.M)


V1_OWNER = re.compile(r"[^\s\[]+\[[a-z0-9-]+\|[^\]\s]+\]@\S+")


def authority(fields, data):
    """The reader rule of `aos_tags.normalize`, without its identity writes: "ok", "quarantine" or "unresolved".

    A quarantined tag is prose. A v1 owner the fleet has not mapped, or an unknown version, is unresolved: the reader
    would map it or refuse the read. Only the reader may decide it, so it is never a verified order."""
    if fields.get("v", "1") not in ("1", "2"):
        return "unresolved"
    if not fields.get("agent"):
        return "quarantine"
    if fields.get("v") == "2":
        seat = data["seats"].get(fields["agent"])
        if not seat or seat["skill"] != fields.get("skill") or fields["agent"].startswith("hist-"):
            return "quarantine"
        if "for" in fields and fields["for"] not in data["seats"] and fields["for"] not in data.get("history", {}):
            return "quarantine"
        return "ok"
    aliases = data.get("aliases") or {}
    owners = [fields[k] for k in ("agent", "for") if k in fields]
    if not all(V1_OWNER.fullmatch(x) for x in owners):
        return "quarantine"
    return "ok" if all(x in aliases for x in owners) else "unresolved"


def tagged(rows, data):
    """Tagged comments, oldest first: (id, action, fields, authority). Read-only: never map or record an owner.
    A tag with a duplicate field is prose, as the reader quarantines it."""
    out = []
    for c in sorted(rows, key=lambda r: r["id"]):
        m = TAG.search(c.get("body") or "")
        if not m:
            continue
        pairs = [x.split("=", 1) for x in m[2].split() if "=" in x]
        fields = dict(pairs)
        if len(fields) != len(pairs):
            continue
        out.append((c["id"], m[1], fields, authority(fields, data)))
    return out


def comment_rows(r, number):
    if not isinstance(r.body, list) or not all(isinstance(c, dict) and type(c.get("id")) is int for c in r.body):
        raise SourceError("comment page unreadable")
    return [
        dict(id=c["id"], body=c.get("body") or "", updated=c.get("updated_at") or c.get("created_at") or "", _n=number)
        for c in r.body
    ]


# --- forge: board ---------------------------------------------------------


def lane_watermark(home, seat) -> int | None:
    """The coordinator's lane acknowledgment (`aos board ack`), or None. Comment IDs grow across every issue,
    so one mark covers the predecessor and the current board."""
    agent = re.sub(r"[^A-Za-z0-9-]", "-", seat["id"].split("[", 1)[0]) or "anon"
    path = home / "board" / f"state-lane-{seat.get('lane')}-{agent}.json"
    try:
        value = json.loads(path.read_text()).get("last_id")
    except (OSError, ValueError, AttributeError):
        return None
    return value if type(value) is int and value >= 0 else None


def coordinators(data):
    return [
        s
        for s in data["seats"].values()
        if live(s) and s["skill"] == "pr-coordinator" and s.get("mode") == "board" and s.get("lane")
    ]


@dataclass
class BoardRead:
    board: int | None
    cursor: dict
    directives: list  # verified orders: (board, comment id, lane, revision), oldest first
    complete: bool
    calls: int = 0
    size: int = 0
    top: int = 0  # the newest comment ID seen on any board
    unresolved: list = field(default_factory=list)  # directives only the reader can resolve, never an order

    observed: set = field(default_factory=set)

    def add(self, board, ids, found):
        # Repeated reads in one pass can see an edit. Only the last complete observation counts.
        seen = {(board, cid) for cid in ids}
        if self.observed & seen:
            for rows in (self.directives, self.unresolved):
                rows[:] = [row for row in rows if row[:2] not in seen]
        self.observed.update(seen)
        for board, cid, lane, revision, verdict in found:
            (self.directives if verdict == "ok" else self.unresolved).append((board, cid, lane, revision))


def pick_board(forge, data, pointer) -> tuple[int | None, str, int]:
    """The open board and its body. More than one open board is an authority gap, never a choice."""
    import aos_state

    r = forge.rest(f"repos/{data['repository']}/issues?labels={BOARD_LABEL}&state=open&per_page=10")
    rows = [x for x in r.body if isinstance(x, dict) and "pull_request" not in x] if isinstance(r.body, list) else None
    if rows is None or any(type(x.get("number")) is not int for x in rows):
        raise SourceError("board list unreadable")
    if not rows:
        return None, "", r.size
    numbers = sorted(x["number"] for x in rows)
    pick = pointer if pointer in numbers else max(rows, key=lambda x: x.get("created_at") or "")["number"]
    chosen = next(x for x in rows if x["number"] == pick)
    try:
        aos_state.validate_board({"body": chosen.get("body") or "", "_open_boards": numbers}, data)
    except aos_state.Refused as exc:
        raise SourceError("board authority mismatch or multiple active boards") from exc
    return pick, chosen.get("body") or "", r.size


def board_directives(rows, data, board):
    """(board, id, lane, revision, authority) for each directive the reader would not quarantine. The revision
    covers the comment body, so an edit is new."""
    bodies = {c["id"]: c["body"] for c in rows}
    return [
        (board, cid, fields.get("lane"), f"{cid}:{store.digest(bodies[cid])}", verdict)
        for cid, action, fields, verdict in tagged(rows, data)
        if action == "directive" and fields.get("lane") and verdict != "quarantine"
    ]


def comment_page(forge, data, board, page, since=None):
    query = f"per_page={PAGE}&page={page}" + (f"&since={since}" if since else "")
    r = forge.rest(f"repos/{data['repository']}/issues/{board}/comments?{query}")
    rows = comment_rows(r, board)
    if any(not isinstance(c.get("body"), str) for c in r.body):
        raise SourceError("board comment body unreadable")
    top = max((c["id"] for c in rows), default=0)
    updated = max((c["updated"] for c in rows), default="")
    return board_directives(rows, data, board), [c["id"] for c in rows], r.size, top, updated


def read_board(forge, data, cursor, pointer=None, pages=None) -> BoardRead:
    """One bounded pass. Reconcile every predecessor, oldest first, before the current board. Never skip the tip.

    The cursor keeps the board ID with its page and newest comment ID. A rotation queues the old board. On a cold
    start the `Previous board` line queues the predecessor. The reader still reads the linked predecessor, so once it
    is caught up it becomes the prior board: each pass probes it with `since` for late or edited directives. When the
    current board is caught up, one probe with `since` finds its edited directives. The two probes take turns first.
    A partial pass keeps its place and reports incomplete."""
    budget = pages or PAGES
    board, body, size = pick_board(forge, data, pointer)
    cur = json.loads(json.dumps(cursor or {}))
    out = BoardRead(board, cur, [], False, 1, size)
    budget -= 1
    if board is None:
        out.complete = True
        return out
    m = PREVIOUS.search(body)
    previous = int(m[1]) if m and int(m[1]) != board else None
    queue = [q for q in cur.get("queue") or () if q.get("board") != board]
    if cur.get("previous"):  # cursor from an earlier version
        queue.append(cur.pop("previous"))
    done = list(cur.get("done") or ())
    prior = cur.get("prior")
    if cur.get("board") != board:
        if cur.get("board") and cur["board"] not in done:
            queue.append(dict(board=cur["board"], page=cur.get("page", 1), last=cur.get("last", 0)))
        for k in ("page", "last", "edits", "updated"):
            cur.pop(k, None)
        cur.update(board=board, page=1, last=0)
    if prior and prior["board"] != previous:  # The reader no longer reads it.
        done.append(prior["board"])
        prior = None
    queue = [q for q in queue if not prior or q["board"] != prior["board"]]
    if previous and not prior and all(q["board"] != previous for q in queue):
        queue.append(dict(board=previous, page=1, last=0))
    queue.sort(key=lambda q: q["board"])
    cur["queue"] = queue
    cur["done"] = done[-8:]
    if prior:
        cur["prior"] = prior
    else:
        cur.pop("prior", None)
    top = max([cur.get("last", 0), cur.get("top", 0)] + [q.get("last", 0) for q in queue])

    out.top = top
    try:
        return _drain_boards(forge, data, board, previous, cur, out, budget, top)
    except SourceError as exc:
        # The cursor already covers each finished page and nothing after it. Keep them; the pass is incomplete.
        out.complete = False
        exc.partial = out
        raise


def _drain_boards(forge, data, board, previous, cur, out, budget, top) -> BoardRead:
    def read(number, page, since=None):
        nonlocal budget, top
        found, ids, got, last, updated = comment_page(forge, data, number, page, since)
        budget -= 1
        out.calls += 1
        out.size += got
        out.add(number, ids, found)
        top = max(top, last)
        out.top = top
        return len(ids), last, updated

    def drain(target):
        """Read pages to the tip. True when the tip was reached within the budget."""
        # Reread the page before the cursor: a deleted comment shifts later comments back one page.
        page = max(1, target.get("page", 1) - 1)
        while budget > 0:
            n, last, updated = read(target["board"], page)
            target["last"] = max(target.get("last", 0), last)
            target["updated"] = max(target.get("updated", ""), updated)
            if n < PAGE:
                target["page"] = page
                return True
            page += 1
            target["page"] = page
        return False

    def probe(number, edits, empty):
        """Page through one `since` window before moving it. Comments come in ID order. An empty window reads
        from the start only when `empty` allows it."""
        while (edits["since"] or empty) and budget > 0:
            n, _, updated = read(number, edits["page"], edits["since"] or None)
            edits["seen"] = max(edits["seen"], updated)
            if n < PAGE:
                return dict(since=max(edits["since"], edits["seen"]), page=1, seen="")
            edits["page"] += 1
        return edits

    fresh = None
    while cur["queue"]:
        target = cur["queue"][0]
        if not drain(target):
            return out
        cur["queue"].pop(0)
        if target["board"] == previous:
            fresh = previous
            cur["prior"] = dict(board=previous, edits=dict(since=target.get("updated", ""), page=1, seen=""))
        else:
            cur["done"] = (cur["done"] + [target["board"]])[-8:]
    if not drain(cur):
        return out
    edits = cur.get("edits") or dict(since=cur.get("updated", ""), page=1, seen="")
    prior = cur.get("prior")
    order = ["prior", "edits"] if cur.get("turn", 0) % 2 == 0 else ["edits", "prior"]
    for probe_of in order:
        if probe_of == "edits":
            edits = probe(board, edits, False)
        elif prior and prior["board"] != fresh:  # A predecessor drained in this pass needs no probe yet.
            prior["edits"] = probe(prior["board"], prior["edits"], True)
    cur["turn"] = (cur.get("turn", 0) + 1) % 2
    cur["edits"] = edits
    cur["top"] = top
    out.directives.sort(key=lambda d: d[1])
    out.complete = True
    out.top = top
    return out


# --- forge: pull requests -------------------------------------------------

PR_FIELDS = (
    "number state headRefOid mergeable reviewDecision "
    "commits(last: 1) { nodes { commit { oid statusCheckRollup { state } } } } "
    "reviewThreads(first: 100) { pageInfo { hasNextPage endCursor } nodes { id isResolved } } "
    "comments(last: 1) { totalCount nodes { databaseId } } "
    "reviews(last: 1) { totalCount nodes { databaseId } } "
    "labels(first: 100) { totalCount nodes { name } }"
)
THREADS = (
    "query($owner: String!, $name: String!, $after: String!) {{ repository(owner: $owner, name: $name) {{ "
    "p{n}: pullRequest(number: {n}) {{ number headRefOid reviewThreads(first: 100, after: $after) {{ "
    "pageInfo {{ hasNextPage endCursor }} nodes {{ id isResolved }} }} }} }} }}"
)
STATES = ("OPEN", "CLOSED", "MERGED")
MERGEABLE = ("MERGEABLE", "CONFLICTING", "UNKNOWN")
SIGNOFF_LABEL = "ci-signoff"
# Tagged acts come from both channels that `aos-status.sh` reads: PR comments and PR reviews.
CHANNELS = ("comments", "reviews")
# Full base sweeps between two full rescans of one PR's tagged acts. A rescan finds edited tags. Counts find deletions.
RECONCILE = 30
MAX_ACTS = 1000  # acts buffered by one scan; past this the PR's acts read as unknown
RELEASES = {"review-release": ("claims", "claimed"), "hold-clear": ("holds", "held")}
TAKES = {"review-claim": ("claims", "claimed"), "hold": ("holds", "held")}


@dataclass
class PullRead:
    evidence: dict  # pr -> facts
    cursor: dict
    complete: bool
    calls: int = 0
    size: int = 0


def thread_page(threads):
    """(unresolved thread IDs, next cursor) of one `reviewThreads` page, or None when the page is malformed."""
    if not isinstance(threads, dict) or not isinstance(threads.get("nodes"), list):
        return None
    info = threads.get("pageInfo")
    if not isinstance(info, dict) or type(info.get("hasNextPage")) is not bool:
        return None
    if not all(
        isinstance(t, dict) and isinstance(t.get("id"), str) and type(t.get("isResolved")) is bool
        for t in threads["nodes"]
    ):
        return None
    more = info.get("endCursor") if info["hasNextPage"] else None
    if info["hasNextPage"] and not isinstance(more, str):
        return None
    return [t["id"] for t in threads["nodes"] if not t["isResolved"]], more


def thread_mark(mark, ids):
    """Add unresolved thread IDs to an order-free identity mark. Page splits never change it. A replaced thread does."""
    value = int(mark or "0", 16)
    for i in ids:
        value = (value + int(store.digest(i), 16)) % (1 << 64)
    return f"{value:016x}"


def tail(conn):
    """[totalCount, newest databaseId] of a `last: 1` connection, or None."""
    if not isinstance(conn, dict) or type(conn.get("totalCount")) is not int or not isinstance(conn.get("nodes"), list):
        return None
    last = conn["nodes"][-1].get("databaseId") if conn["nodes"] and isinstance(conn["nodes"][-1], dict) else 0
    if type(last) is not int or (conn["totalCount"] and not last):
        return None
    return [conn["totalCount"], last]


def node_facts(node):
    """The facts of one PR node, or None when a field is missing or malformed. A partial record never replaces good
    evidence. CI counts only for the head commit. A label list past one page reads as unknown, never as absent."""
    head = node.get("headRefOid")
    if not isinstance(head, str) or not head or node.get("state") not in STATES:
        return None
    if node.get("mergeable") not in MERGEABLE or "reviewDecision" not in node:
        return None
    commits = (node.get("commits") or {}).get("nodes") if isinstance(node.get("commits"), dict) else None
    labels = node.get("labels")
    if not isinstance(commits, list) or not isinstance(labels, dict) or type(labels.get("totalCount")) is not int:
        return None
    names = labels.get("nodes")
    if not isinstance(names, list) or not all(isinstance(x, dict) and isinstance(x.get("name"), str) for x in names):
        return None
    threads, comments, reviews = (
        thread_page(node.get("reviewThreads")),
        tail(node.get("comments")),
        tail(node.get("reviews")),
    )
    if threads is None or comments is None or reviews is None:
        return None
    commit = ((commits[-1] if commits else None) or {}).get("commit") or {}
    ci = (commit.get("statusCheckRollup") or {}).get("state") if commit.get("oid") == head else None
    label = any(x["name"] == SIGNOFF_LABEL for x in names) or (None if labels["totalCount"] > len(names) else False)
    return dict(
        head=head,
        state=node["state"],
        mergeable=node["mergeable"],
        review=node["reviewDecision"],
        ci=ci,
        label=label,
        threads=threads,
        comments=comments,
        reviews=reviews,
    )


def pr_act(row, data):
    """One tagged PR act as `board_core.acts` reads it after `aos_tags.normalize`, or None for prose or a quarantined
    tag. Read-only: a v1 owner is never mapped. Only a v2 act from a known seat with the same skill is verified."""
    m = TAG.search(row.get("body") or "")
    if not m:
        return None
    pairs = [x.split("=", 1) for x in m[2].split() if "=" in x]
    fields = dict(pairs)
    agent = fields.get("agent", "")
    if len(fields) != len(pairs) or fields.get("v", "1") not in ("1", "2") or not agent:
        return None
    verified = False
    if fields.get("v") == "2":
        seat = data["seats"].get(agent)
        named = fields.get("for")
        if not seat or seat["skill"] != fields.get("skill") or agent.startswith("hist-"):
            return None
        if named and named not in data["seats"] and named not in data.get("history", {}):
            return None
        verified = True
    ids = sorted({int(x) for x in fields.get("ids", "").split(",") if x.strip().isdigit()})
    return [
        row["at"],
        row["id"],
        m[1],
        agent,
        fields.get("skill"),
        fields.get("head"),
        fields.get("for"),
        ids,
        verified,
    ]


def empty_review():
    return dict(claims={}, claimed=[], holds={}, held=[], findings=[], signoff=None, last=None)


def fold(state, act):
    """Apply one act in order, the rule of `board_core.pr_review`. Any later act but a release voids a signoff.
    The state is bounded by seats and open findings, never by the length of the thread."""
    at, cid, action, agent, skill, head, named, ids, verified = act
    if state["signoff"] and action != "review-release":
        state["signoff"] = None
    if action in TAKES:
        standing, ever = TAKES[action]
        state[standing][agent] = cid
        state[ever] = sorted(set(state[ever]) | {agent})
    elif action in RELEASES:
        standing, ever = RELEASES[action]
        if named:
            state[standing].pop(named, None)
        elif agent in state[ever]:
            state[standing].pop(agent, None)
        else:
            state[standing].clear()
        if action == "review-release":
            state["release"] = cid
    elif action == "finding":
        state["findings"].append(cid)
    elif action == "finding-ack":
        state["findings"] = [i for i in state["findings"] if i not in ids]
    elif action == "signoff":
        state["signoff"] = [cid, head, agent, skill, verified]
    elif action in ("verdict", "reopen"):
        state[action] = [cid, head]
    state["last"] = [at, cid]


def review_state(state, head, owner):
    """The PR's review facts. A signoff counts only from the verified assigned owner at the current head."""
    if state.get("overflow"):
        return dict(overflow=True)
    out = {}
    s = state.get("signoff")
    if s and s[1] == head and s[2] == owner and s[3] == "pr-owner" and s[4]:
        out["signoff"] = s[:2]
    for key in ("findings", "holds", "claims"):
        if state.get(key):
            out[key] = sorted(state[key])
    for key in ("release", "verdict", "reopen"):
        if state.get(key):
            out[key] = state[key]
    return out


def act_rows(r, channel):
    if not isinstance(r.body, list) or not all(isinstance(c, dict) and type(c.get("id")) is int for c in r.body):
        raise SourceError(f"{channel} page unreadable")
    stamp = "created_at" if channel == "comments" else "submitted_at"
    return [dict(id=c["id"], body=c.get("body") or "", at=c.get(stamp) or "") for c in r.body]


def new_scan(round_):
    return dict(
        state=empty_review(),
        sig={ch: [0, 0] for ch in CHANNELS},
        pos={ch: dict(page=1, last=0) for ch in CHANNELS},
        checked=round_,
    )


def plan_sync(scan, target, round_):
    """The follow-up reads that bring the PR's acts up to its counts, or None. A count or newest ID that went down
    means a deletion: rescan in full. A due reconciliation rescans in the background."""
    sig = scan["sig"]
    shrank = any(target[ch][0] < sig[ch][0] or target[ch][1] < sig[ch][1] for ch in CHANNELS)
    changed = [ch for ch in CHANNELS if target[ch] != sig[ch]]
    if shrank or round_ - scan.get("checked", round_) >= RECONCILE:
        return full_sync(target, wait=bool(changed))
    if changed:
        return dict(mode="new", channels=changed, wait=True, target=target, at={}, end={}, rows={}, acts=[])
    return None


def full_sync(target, wait):
    channels = [ch for ch in CHANNELS if target[ch][0] > 0]
    return dict(mode="full", channels=channels, wait=wait, target=target, at={}, end={}, rows={}, acts=[])


def read_prs(forge, data, cursor, numbers, pages=None, page=None) -> PullRead:
    """One bounded pass over outstanding PRs. Alternate base pages with follow-up work so neither starves.

    Follow-up work finishes a PR's evidence before it is published: review threads past the first 100, and the
    tagged comments and reviews since the last scan. Until then the last good evidence stands. A periodic full
    rescan runs behind newer work and never holds evidence back. A missing or partial PR record is retried first on
    the next base page. Durable state lives in the cursor."""
    budget, page = pages or PAGES, page or PAGE
    owner_name, name = data["repository"].split("/", 1)
    cur = json.loads(json.dumps(cursor or {}))
    wanted = {str(n) for n in numbers}
    offset = int(cur.get("offset", 0))
    if offset >= len(numbers):
        offset = 0
    round_ = int(cur.get("round", 0))
    scans = {k: v for k, v in (cur.get("scans") or {}).items() if k in wanted and "sig" in v}
    work = {k: v for k, v in (cur.get("work") or {}).items() if k in scans}
    retry = [k for k in cur.get("retry") or () if k in wanted]
    out = PullRead({}, cur, False)
    missing = False
    turn = int(cur.get("turn", 0))

    follow = cur.get("follow") or {}

    def waits(key):
        sync = scans[key].get("sync")
        return bool(sync and sync["wait"])

    def publish(key, base):
        scans[key]["base"] = base
        out.evidence[int(key)] = dict(
            base, acts=review_state(scans[key]["state"], base["head"], owner_of(data, int(key)))
        )

    def finish(key):
        item = work.get(key)
        if item and not item.get("threads") and not waits(key):
            publish(key, item["base"])
            work.pop(key)

    def base_page():
        nonlocal offset, missing, retry, round_
        first = retry[: max(1, page // 2)]
        chunk = list(first)
        end = offset
        while end < len(numbers) and len(chunk) < page:
            if str(numbers[end]) not in chunk:
                chunk.append(str(numbers[end]))
            end += 1
        fields = " ".join(f"p{int(k)}: pullRequest(number: {int(k)}) {{ {PR_FIELDS} }}" for k in chunk)
        query = f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {fields} }} }}"
        r = forge.graphql(query, dict(owner=owner_name, name=name))
        offset = end
        retry = [k for k in retry if k not in chunk]
        out.calls += 1
        out.size += r.size
        repo = (r.body.get("data") or {}).get("repository") or {}
        for key in chunk:
            node = repo.get(f"p{key}")
            facts = node_facts(node) if isinstance(node, dict) and node.get("number") == int(key) else None
            if facts is None:
                missing = True
                retry.append(key)
                continue  # Never clear work or evidence from a missing or partial answer.
            scan = scans.setdefault(key, new_scan(round_))
            # GitHub answers UNKNOWN while it computes. Keep the last known value at the same head.
            known = scan.get("mergeable")
            if facts["mergeable"] != "UNKNOWN":
                scan["mergeable"] = [facts["head"], facts["mergeable"]]
            elif known and known[0] == facts["head"]:
                facts["mergeable"] = known[1]
            base = {k: facts[k] for k in ("head", "state", "mergeable", "review", "ci")}
            base["ci_signoff"] = facts["label"]
            ids, more = facts["threads"]
            prior = work.get(key)
            if prior and prior["base"]["head"] == facts["head"]:
                prior["base"].update(base)  # Keep a pager in progress. A base page never restarts it.
            else:
                base.update(unresolved=len(ids), threads=thread_mark(None, ids))
                work[key] = dict(base=base, threads=dict(after=more) if more else None)
            target = {ch: facts[ch] for ch in CHANNELS}
            sync = scan.get("sync")
            if sync is None:
                start(key, plan_sync(scan, target, round_))
            elif not sync["wait"] and any(target[ch] != scan["sig"][ch] for ch in CHANNELS):
                sync["wait"] = True  # New acts during a background rescan: the rescan reads them, so wait for it.
            finish(key)
        if offset >= len(numbers):
            offset = 0
            round_ += 1
            return True
        return False

    def start(key, sync):
        scans[key]["sync"] = sync
        if sync and not sync["channels"]:
            settle(key)  # Nothing to read: every channel is empty.

    def short(scan, sync):
        """True when a channel read fewer rows, or an older newest ID, than the base page counted. New rows past the
        count are fine: they came after the base page."""
        new = sync["mode"] == "new"
        for ch in CHANNELS:
            count, newest = sync["target"][ch]
            if new and ch not in sync["end"]:
                continue  # unchanged since the last scan
            rows = sync["rows"].get(ch, 0) + (scan["sig"][ch][0] if new else 0)
            last = max((sync["end"].get(ch) or {}).get("last", 0), scan["sig"][ch][1] if new else 0)
            if rows < count or last < newest:
                return True
        return False

    def settle(key):
        """Apply a finished scan. A new act older than the applied state, or fewer rows than counted, means the
        thread changed under the scan: rescan in full. A full scan short of the counts keeps the last good acts and
        evidence, and retries the PR as a gap."""
        nonlocal missing
        scan = scans[key]
        sync = scan["sync"]
        acts = sorted(sync["acts"], key=lambda a: (a[0], a[1]))
        if sync["mode"] == "full" and short(scan, sync):
            scan["sync"] = None
            work.pop(key, None)
            missing = True
            retry.append(key)
            return
        if sync["mode"] == "new":
            last = scan["state"].get("last")
            if short(scan, sync) or (last and acts and (acts[0][0], acts[0][1]) <= tuple(last)):
                start(key, full_sync(sync["target"], wait=True))
                return
            for act in acts:
                fold(scan["state"], act)
            for ch, end in sync["end"].items():
                scan["sig"][ch] = [scan["sig"][ch][0] + sync["rows"][ch], max(scan["sig"][ch][1], end["last"])]
                scan["pos"][ch] = dict(page=end["page"], last=max(scan["pos"][ch]["last"], end["last"]))
        else:
            base = scan.get("base") or {}
            before = review_state(scan["state"], base.get("head"), owner_of(data, int(key)))
            state = empty_review()
            if sync.get("overflow"):
                state["overflow"] = True
            else:
                for act in acts:
                    fold(state, act)
            scan["state"] = state
            for ch in CHANNELS:
                end = sync["end"].get(ch, dict(page=1, last=0))
                scan["sig"][ch] = [sync["rows"].get(ch, 0), end["last"]]
                scan["pos"][ch] = dict(end)
            scan["checked"] = round_
            if (
                not sync["wait"]
                and key not in work
                and base
                and before != review_state(state, base["head"], owner_of(data, int(key)))
            ):
                publish(key, base)  # A background rescan changed the acts: publish them on the last base.
        scan["sync"] = None

    def read_acts(key):
        scan = scans[key]
        sync = scan["sync"]
        ch = sync["channels"][0]
        if sync["mode"] == "full":
            q = sync["at"].get(ch, 1)
        else:  # Reread the page before the place once: a deleted comment shifts later ones back.
            q = sync["at"].get(ch) or max(1, scan["pos"][ch]["page"] - 1)
        path = f"issues/{key}/comments" if ch == "comments" else f"pulls/{key}/reviews"
        r = forge.rest(f"repos/{data['repository']}/{path}?per_page={PAGE}&page={q}")
        rows = act_rows(r, ch)
        floor = 0 if sync["mode"] == "full" else scan["pos"][ch]["last"]
        fresh = [row for row in rows if row["id"] > floor]
        sync["rows"][ch] = sync["rows"].get(ch, 0) + len(fresh)
        sync["acts"] += [a for a in (pr_act(row, data) for row in fresh) if a]
        if len(sync["acts"]) > MAX_ACTS:
            sync["acts"], sync["overflow"] = [], True
            if sync["mode"] == "new":
                scan["sync"] = dict(full_sync(sync["target"], wait=True), overflow=True)
                return r
        end = sync["end"].setdefault(ch, dict(page=q, last=floor))
        end["last"] = max([end["last"]] + [row["id"] for row in rows])
        if len(rows) < PAGE:
            end["page"] = q
            sync["channels"].pop(0)
        else:
            sync["at"][ch] = q + 1
        if not sync["channels"]:
            settle(key)
        return r

    def follow_up():
        """Rotate within each priority, reserving every fourth contested slot for background scans."""
        nonlocal missing
        fore = [k for k in work if work[k].get("threads") or waits(k)]
        back = [k for k in scans if scans[k].get("sync") and not waits(k)]
        if not fore and not back:
            return False
        slot = follow.get("slot", 0)
        priority = "back" if back and (not fore or slot == 3) else "fore"
        if fore and back:
            follow["slot"] = (slot + 1) % 4
        last = follow.get(priority, 0)
        keys = back if priority == "back" else fore
        key = min(keys, key=lambda k: (int(k) <= last, int(k)))
        # Advance only the scheduling pointer on failure. Keep that PR's page for the next attempt.
        follow[priority] = int(key)
        item = work.get(key)
        if item and item.get("threads"):
            r = forge.graphql(
                THREADS.format(n=int(key)), dict(owner=owner_name, name=name, after=item["threads"]["after"])
            )
            node = ((r.body.get("data") or {}).get("repository") or {}).get(f"p{key}")
            more = None
            if isinstance(node, dict) and node.get("headRefOid") == item["base"]["head"]:
                more = thread_page(node.get("reviewThreads"))
            if more is None:  # The head moved or the answer is partial: the next base page starts over.
                work.pop(key)
                missing = True
                retry.append(key)
            else:
                item["base"]["unresolved"] += len(more[0])
                item["base"]["threads"] = thread_mark(item["base"]["threads"], more[0])
                item["threads"] = dict(after=more[1]) if more[1] else None
        else:
            r = read_acts(key)
        out.calls += 1
        out.size += r.size
        finish(key)
        return True

    wrapped = False
    try:
        while budget > 0:
            done = (turn % 2 == 1 or wrapped) and follow_up()
            if not done and not wrapped and numbers:
                wrapped = base_page()
                done = True
            if not done and not follow_up():
                break
            budget -= 1
            turn += 1
    except SourceError as exc:
        # A failed request never advances its page. Keep the evidence and place of every finished request.
        exc.partial = out
        raise
    finally:
        out.cursor = dict(
            offset=offset,
            turn=turn % 2,
            round=round_,
            work=work,
            scans=scans,
            follow=follow,
            retry=list(dict.fromkeys(retry)),
        )
    out.complete = wrapped and not work and not missing and not retry
    return out

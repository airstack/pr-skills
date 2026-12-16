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
        import aos_inbox

        for seat in seats.values():
            if not live(seat):
                continue
            # A seat between executions keeps its pending messages.
            box = aos_inbox.Inbox(data, inbox_db, seat, binding.active(seat) or {"id": "-"})
            for row in box.messages(seat):
                source = "control" if row["op"] == "control" else "inbox"
                subject = f"{row['scope']}:{row['target']}:{row['slot'] or '-'}" if row["slot"] else f"msg:{row['id']}"
                snap.add(
                    source, seat["id"], subject, str(row["id"]), source, source if source == "control" else "normal"
                )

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
    for did, row in data.get("decisions", {}).items():
        status = row.get("status")
        # Expiry changes who can act. Only the decision command can update the ledger.
        if status == "pending" and now is not None and row.get("deadline") is not None and now >= row["deadline"]:
            status = "expired"
        target = {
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
HEX40 = re.compile(r"[0-9a-f]{40}")
PREVIOUS = re.compile(r"^Previous board: #(\d+)", re.M)


def tagged(rows, data):
    """Tagged comments, oldest first: (id, action, fields, verified). Read-only: never map or record an owner.
    A v2 tag is verified when its agent is a known seat with the same skill. A malformed tag is prose."""
    out = []
    for c in sorted(rows, key=lambda r: r["id"]):
        m = TAG.search(c.get("body") or "")
        if not m:
            continue
        pairs = [x.split("=", 1) for x in m[2].split() if "=" in x]
        fields = dict(pairs)
        if len(fields) != len(pairs) or fields.get("v", "1") not in ("1", "2"):
            continue
        seat = data["seats"].get(fields.get("agent", ""))
        verified = fields.get("v") == "2" and bool(seat) and seat["skill"] == fields.get("skill")
        out.append((c["id"], m[1], fields, verified))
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
    directives: list  # (board, comment id, lane, revision), oldest first
    complete: bool
    calls: int = 0
    size: int = 0
    top: int = 0  # the newest comment ID seen on any board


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
    """(board, id, lane, revision) for each directive. The revision covers the comment body, so an edit is new."""
    bodies = {c["id"]: c["body"] for c in rows}
    return [
        (board, cid, fields.get("lane"), f"{cid}:{store.digest(bodies[cid])}")
        for cid, action, fields, _ in tagged(rows, data)
        if action == "directive" and fields.get("lane")
    ]


def comment_page(forge, data, board, page, since=None):
    query = f"per_page={PAGE}&page={page}" + (f"&since={since}" if since else "")
    r = forge.rest(f"repos/{data['repository']}/issues/{board}/comments?{query}")
    rows = comment_rows(r, board)
    top = max((c["id"] for c in rows), default=0)
    updated = max((c["updated"] for c in rows), default="")
    return board_directives(rows, data, board), len(rows), r.size, top, updated


def read_board(forge, data, cursor, pointer=None, pages=None) -> BoardRead:
    """One bounded pass. Reconcile every predecessor, oldest first, before the current board. Never skip the tip.

    The cursor keeps the board ID with its page and newest comment ID. A rotation queues the old board. On a cold
    start the `Previous board` line queues the predecessor. When the current board is caught up, one probe with
    `since` finds edited directives. A partial pass keeps its place and reports incomplete."""
    budget = pages or PAGES
    board, body, size = pick_board(forge, data, pointer)
    cur = json.loads(json.dumps(cursor or {}))
    out = BoardRead(board, cur, [], False, 1, size)
    budget -= 1
    if board is None:
        out.complete = True
        return out
    queue = [q for q in cur.get("queue") or () if q.get("board") != board]
    if cur.get("previous"):  # cursor from an earlier version
        queue.append(cur.pop("previous"))
    done = list(cur.get("done") or ())
    if cur.get("board") != board:
        if cur.get("board") and cur["board"] not in done:
            queue.append(dict(board=cur["board"], page=cur.get("page", 1), last=cur.get("last", 0)))
        for k in ("page", "last", "edits", "updated"):
            cur.pop(k, None)
        cur.update(board=board, page=1, last=0)
    m = PREVIOUS.search(body)
    previous = int(m[1]) if m else None
    if previous and previous != board and previous not in done and all(q["board"] != previous for q in queue):
        queue.append(dict(board=previous, page=1, last=0))
    queue.sort(key=lambda q: q["board"])
    cur["queue"] = queue
    cur["done"] = done[-8:]
    top = max([cur.get("last", 0), cur.get("top", 0)] + [q.get("last", 0) for q in queue])

    out.top = top
    try:
        return _drain_boards(forge, data, board, cur, out, budget, top)
    except SourceError as exc:
        # The cursor already covers each finished page and nothing after it. Keep them; the pass is incomplete.
        out.complete = False
        exc.partial = out
        raise


def _drain_boards(forge, data, board, cur, out, budget, top) -> BoardRead:
    def drain(target):
        """Read pages to the tip. True when the tip was reached within the budget."""
        nonlocal budget, top
        # Reread the page before the cursor: a deleted comment shifts later comments back one page.
        page = max(1, target.get("page", 1) - 1)
        while budget > 0:
            found, n, got, last, updated = comment_page(forge, data, target["board"], page)
            budget -= 1
            out.calls += 1
            out.size += got
            out.directives += found
            target["last"] = max(target.get("last", 0), last)
            target["updated"] = max(target.get("updated", ""), updated)
            top = max(top, last)
            out.top = top
            if n < PAGE:
                target["page"] = page
                return True
            page += 1
            target["page"] = page
        return False

    while cur["queue"]:
        target = cur["queue"][0]
        if not drain(target):
            return out
        cur["queue"].pop(0)
        cur["done"] = (cur["done"] + [target["board"]])[-8:]
    if not drain(cur):
        return out
    # Edited directives on the current board, when the budget allows. Comments come in ID order, so page through
    # one `since` window before moving it.
    edits = cur.get("edits") or dict(since=cur.get("updated", ""), page=1, seen="")
    while edits["since"] and budget > 0:
        found, n, got, last, updated = comment_page(forge, data, board, edits["page"], edits["since"])
        budget -= 1
        out.calls += 1
        out.size += got
        out.directives += found
        top = max(top, last)
        out.top = top
        edits["seen"] = max(edits["seen"], updated)
        if n < PAGE:
            edits = dict(since=max(edits["since"], edits["seen"]), page=1, seen="")
            break
        edits["page"] += 1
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
    "reviewThreads(first: 100) { pageInfo { hasNextPage endCursor } nodes { isResolved } } "
    "comments(last: 1) { totalCount nodes { databaseId } }"
)
THREADS = (
    "query($owner: String!, $name: String!, $after: String!) {{ repository(owner: $owner, name: $name) {{ "
    "p{n}: pullRequest(number: {n}) {{ number headRefOid reviewThreads(first: 100, after: $after) {{ "
    "pageInfo {{ hasNextPage endCursor }} nodes {{ isResolved }} }} }} }} }}"
)
# Tagged PR acts that change what an owner or merger must check, with no change to PR state.
PR_ACTIONS = ("verdict", "finding", "finding-ack", "signoff", "review-release", "hold", "hold-clear", "reopen")


@dataclass
class PullRead:
    evidence: dict  # pr -> facts
    cursor: dict
    complete: bool
    calls: int = 0
    size: int = 0


def node_facts(node):
    """Base facts of one PR node. CI counts only for the head commit. An unknown count is never zero."""
    commit = ((((node.get("commits") or {}).get("nodes") or [{}])[-1] or {}).get("commit")) or {}
    head = node.get("headRefOid")
    ci = (commit.get("statusCheckRollup") or {}).get("state") if commit.get("oid", head) == head else None
    threads = node.get("reviewThreads") or {}
    nodes = threads.get("nodes")
    comments = node.get("comments") or {}
    last = ((comments.get("nodes") or [{}])[-1] or {}).get("databaseId")
    return dict(
        head=head,
        state=node.get("state"),
        mergeable=node.get("mergeable"),
        review=node.get("reviewDecision"),
        ci=ci,
        unresolved=None if nodes is None else sum(1 for t in nodes if isinstance(t, dict) and not t.get("isResolved")),
        more=(threads.get("pageInfo") or {}).get("endCursor")
        if (threads.get("pageInfo") or {}).get("hasNextPage")
        else None,
        comments=[comments.get("totalCount"), last] if "totalCount" in comments else None,
    )


def summarize(acts, head, owner):
    """Newest verified act per kind. A signoff counts only from the assigned owner at the current head."""
    out = {}
    for cid, action, fields, verified in acts:
        if action not in PR_ACTIONS or not verified:
            continue
        if action == "signoff" and (fields.get("agent") != owner or fields.get("head") != head):
            continue
        if action in ("verdict", "finding", "finding-ack", "signoff") and not HEX40.fullmatch(fields.get("head", "")):
            continue
        n = out.get(action, [0, 0, None])[1] + 1
        out[action] = [cid, n, fields.get("head")]
    return out


def read_prs(forge, data, cursor, numbers, pages=None, page=None) -> PullRead:
    """One bounded pass over outstanding PRs. Alternate base pages with follow-up work so neither starves.

    Follow-up work finishes a PR's evidence before it is published: review threads past the first 100, and the
    tagged comments since the last scan. Until then the last good evidence stands. A partial GraphQL answer drops
    only the PRs it names. Durable state lives in the cursor."""
    budget, page = pages or PAGES, page or PAGE
    owner_name, name = data["repository"].split("/", 1)
    cur = json.loads(json.dumps(cursor or {}))
    wanted = {str(n) for n in numbers}
    offset = int(cur.get("offset", 0))
    if offset >= len(numbers):
        offset = 0
    work = {k: v for k, v in (cur.get("work") or {}).items() if k in wanted}
    scans = {k: v for k, v in (cur.get("scans") or {}).items() if k in wanted}
    out = PullRead({}, cur, False)
    missing = False
    turn = int(cur.get("turn", 0))

    def finish(key):
        item = work.get(key)
        if item and item.get("threads") is None and not item.get("scan"):
            facts = dict(item["base"])
            log = [tuple(x) for x in scans.get(key, {}).get("log", ())]
            facts["acts"] = summarize(log, facts["head"], owner_of(data, int(key)))
            out.evidence[int(key)] = facts
            work.pop(key)

    def base_page():
        nonlocal offset, missing
        chunk = numbers[offset : offset + page]
        fields = " ".join(f"p{n}: pullRequest(number: {int(n)}) {{ {PR_FIELDS} }}" for n in chunk)
        query = f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {fields} }} }}"
        r = forge.graphql(query, dict(owner=owner_name, name=name))
        out.calls += 1
        out.size += r.size
        repo = (r.body.get("data") or {}).get("repository") or {}
        for n in chunk:
            node = repo.get(f"p{n}")
            if not isinstance(node, dict) or node.get("number") != n or not node.get("headRefOid"):
                missing = True
                continue  # Never clear work from a missing or partial answer.
            facts = node_facts(node)
            key = str(n)
            scan = scans.setdefault(key, dict(page=1, last=0, seen=None, log=[]))
            prior = work.get(key)
            if prior and prior["base"]["head"] == facts["head"]:
                # Keep a pager in progress. A base page never restarts it.
                prior["base"].update((k, v) for k, v in facts.items() if k not in ("more", "comments", "unresolved"))
                if facts["comments"] is not None and facts["comments"] != scan["seen"]:
                    prior["scan"] = facts["comments"]
                continue
            item = dict(base={k: v for k, v in facts.items() if k not in ("more", "comments")})
            item["threads"] = dict(after=facts["more"], unresolved=facts["unresolved"]) if facts["more"] else None
            if facts["unresolved"] is None:
                missing = True
                continue
            if facts["comments"] is None:
                item["base"]["acts_unknown"] = True  # No comment count: never report a clean thread.
            elif facts["comments"][0] == 0:
                scan.update(seen=facts["comments"], log=[])  # Nothing to scan.
            elif facts["comments"] != scan["seen"]:
                item["scan"] = facts["comments"]
            work[key] = item
            finish(key)
        offset += len(chunk)
        if offset >= len(numbers):
            offset = 0
            return True
        return False

    def follow_up():
        """One request for the oldest unfinished PR. Returns False when nothing waits."""
        for key in sorted(work, key=int):
            item = work[key]
            if item.get("threads"):
                t = item["threads"]
                r = forge.graphql(THREADS.format(n=int(key)), dict(owner=owner_name, name=name, after=t["after"]))
                node = ((r.body.get("data") or {}).get("repository") or {}).get(f"p{key}")
                if not isinstance(node, dict) or node.get("headRefOid") != item["base"]["head"]:
                    work.pop(key)  # The head moved or the answer is partial: the next base page starts over.
                else:
                    more = node_facts(node)
                    if more["unresolved"] is None:
                        work.pop(key)
                    else:
                        t["unresolved"] += more["unresolved"]
                        item["base"]["unresolved"] = t["unresolved"]
                        item["threads"] = dict(after=more["more"], unresolved=t["unresolved"]) if more["more"] else None
            else:
                scan = scans[key]
                # A new scan rereads the page before its place once: a deleted comment shifts later ones back.
                q = scan.get("at") or max(1, scan["page"] - 1)
                r = forge.rest(f"repos/{data['repository']}/issues/{key}/comments?per_page={PAGE}&page={q}")
                rows = comment_rows(r, int(key))
                fresh = [list(x) for x in tagged(rows, data) if x[0] > scan["last"] and x[1] in PR_ACTIONS]
                scan["log"] = (scan["log"] + fresh)[-64:]
                scan["last"] = max([scan["last"]] + [c["id"] for c in rows])
                if len(rows) < PAGE:
                    scan["page"] = q
                    scan["seen"] = item.pop("scan")
                    scan.pop("at", None)
                else:
                    scan["at"] = q + 1
            out.calls += 1
            out.size += r.size
            finish(key)
            return True
        return False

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
        # A failed request changes no cursor state. Keep the evidence and place of every finished request.
        out.cursor = dict(offset=offset, turn=turn % 2, work=work, scans=scans)
        exc.partial = out
        raise
    out.complete = wrapped and not work and not missing
    out.cursor = dict(offset=offset, turn=turn % 2, work=work, scans=scans)
    return out

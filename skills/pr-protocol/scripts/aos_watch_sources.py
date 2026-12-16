"""Watch sources. Local reads are complete snapshots. Forge reads are bounded pages with durable cursors.

Every function here is read-only. The collector publishes the results under the fleet lock.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field

import aos_binding as binding
import aos_watch_store as store

PAGE = 100
PAGES = 4
BOARD_LABEL = "active-board"
LIVE = ("assigned", "active")


class SourceError(Exception):
    def __init__(self, detail, retry_after=None):
        super().__init__(detail)
        self.retry_after = retry_after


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

    def _call(self, args) -> Response:
        try:
            proc = self.run(["gh", "api", "--include", *args], capture_output=True, text=True, timeout=self.timeout)
        except FileNotFoundError as exc:
            raise SourceError("gh not found") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise SourceError(f"{type(exc).__name__}") from exc
        status, headers, text = parse_include(proc.stdout or "")
        try:
            body = json.loads(text) if text.strip() else None
        except ValueError:
            body = None
        wait = retry_after(status, headers, body)
        if wait is not None:
            raise SourceError(f"rate limited|status={status}", wait)
        if proc.returncode != 0 or status >= 300 or body is None:
            raise SourceError(f"status={status}|exit={proc.returncode}")
        return Response(status, headers, body, len(text.encode()))

    def rest(self, path: str) -> Response:
        return self._call([path])

    def graphql(self, query: str, variables: dict) -> Response:
        args = ["graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            args += ["-f", f"{k}={v}"]
        response = self._call(args)
        if not isinstance(response.body, dict) or response.body.get("errors") or "data" not in response.body:
            raise SourceError("graphql errors")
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


def local(data, inbox_db, now=None) -> Snapshot:
    """Read control, inbox, classification, decision, effect and landing state. No network."""
    import aos_mail_store as mail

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

    # Reviews: a complete reader set at a head, even with unchanged PR state.
    for key, plan in data.get("reviews", {}).items():
        owner = plan.get("owner")
        if owner not in seats or not live(seats[owner]):
            continue
        roster = list(plan.get("readers", ())) + list(plan.get("cold", ()))
        results = plan.get("results", {})
        verdicts = sorted((sid, r.get("verdict"), r.get("execution")) for sid, r in results.items())
        snap.fact(owner, "review", key, verdicts)
        if roster and set(roster) <= set(results):
            snap.add("review", owner, f"pr:{key}", store.digest(plan.get("id"), plan.get("head"), verdicts), "signoff")
        elif results:
            blocked = any(r.get("verdict") == "BLOCKS" for r in results.values())
            if blocked and set(plan.get("readers", ())) <= set(results):
                snap.add(
                    "review", owner, f"pr:{key}", store.digest(plan.get("id"), plan.get("head"), verdicts), "blocks"
                )

    # Classification: the material revision for the PR's owner. Identical retries collapse.
    for key, ruling in data.get("classifications", {}).items():
        owner = owner_of(data, int(key)) if str(key).isdigit() else None
        if owner and live(seats[owner]):
            revision = store.digest(ruling.get("revision"), ruling.get("level"), ruling.get("owner"))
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
    if lease.get("phase") == "offered" and lease.get("root") in seats and live(seats[lease["root"]]):
        snap.add("landing", lease["root"], "offer", str(lease.get("generation")), "offer")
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
    queued = {(row["owner"], row["pr"]) for row in landing.get("queue", ())}
    for owner, a in data.get("assignments", {}).items():
        if a.get("frozen"):
            snap.blocked.add(owner)
        if a.get("terminal") != "land" or owner not in seats or not live(seats[owner]):
            continue
        for pr in a.get("prs", ()):
            plan = data.get("reviews", {}).get(str(pr))
            if not plan or plan.get("owner") != owner or (owner, pr) in queued or lease.get("pr") == pr:
                continue
            roster = list(plan.get("readers", ())) + list(plan.get("cold", ()))
            results = plan.get("results", {})
            if roster and set(roster) <= set(results) and all(r.get("verdict") != "BLOCKS" for r in results.values()):
                snap.add("landing", owner, f"enqueue:{pr}", store.digest(plan.get("id"), plan.get("head")), "enqueue")

    # Completed children count as progress for their parent.
    for seat in seats.values():
        if seat.get("status") == "completed" and seat.get("parent") in seats:
            snap.fact(seat["parent"], "completed", seat["id"])
    return snap


# --- forge: board ---------------------------------------------------------


def lane_watermark(home, seat) -> int | None:
    """The coordinator's verified lane acknowledgment (`aos board ack`), or None."""
    agent = re.sub(r"[^A-Za-z0-9-]", "-", seat["id"].split("[", 1)[0]) or "anon"
    path = home / "board" / f"state-lane-{seat.get('lane')}-{agent}.json"
    try:
        value = json.loads(path.read_text()).get("last_id")
    except (OSError, ValueError, AttributeError):
        return None
    return value if type(value) is int else None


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
    directives: list  # (board, comment id, lane, revision)
    complete: bool
    calls: int = 0
    size: int = 0


def pick_board(forge, data, pointer) -> tuple[int | None, int, int]:
    import aos_state

    r = forge.rest(f"repos/{data['repository']}/issues?labels={BOARD_LABEL}&state=open&per_page=10")
    rows = [x for x in r.body if isinstance(x, dict) and "pull_request" not in x] if isinstance(r.body, list) else None
    if rows is None:
        raise SourceError("board list unreadable")
    if not rows:
        return None, 1, r.size
    numbers = {x["number"] for x in rows}
    pick = pointer if pointer in numbers else max(rows, key=lambda x: x["created_at"])["number"]
    chosen = next(x for x in rows if x["number"] == pick)
    try:
        aos_state.validate_board({"body": chosen.get("body") or "", "_open_boards": [pick]}, data)
    except aos_state.Refused as exc:
        raise SourceError("board authority mismatch") from exc
    return pick, 1, r.size


def comment_page(forge, data, board, page):
    import board_core

    r = forge.rest(f"repos/{data['repository']}/issues/{board}/comments?per_page={PAGE}&page={page}")
    if not isinstance(r.body, list):
        raise SourceError("comment page unreadable")
    rows = [dict(id=c["id"], created_at=c["created_at"], body=c.get("body") or "", _number=board) for c in r.body]
    try:
        found = board_core.acts(rows, board)
    except Exception as exc:  # noqa: BLE001 — a broken read is a source gap
        raise SourceError(f"comment parse|{type(exc).__name__}") from exc
    bodies = {c["id"]: c.get("body") or "" for c in r.body}
    directives = [
        (board, a["id"], a["fields"].get("lane"), f"{a['id']}:{store.digest(bodies.get(a['id']))}")
        for a in found
        if a["action"] == "directive"
    ]
    return directives, len(r.body), r.size, max((c["id"] for c in r.body), default=0)


def read_board(forge, data, cursor, pointer=None, pages=None) -> BoardRead:
    """One bounded pass. Finish a predecessor before the new board. Never skip the tip."""
    pages = pages or PAGES
    board, calls, size = pick_board(forge, data, pointer)
    out = BoardRead(board, dict(cursor or {}), [], False, calls, size)
    cur = out.cursor
    if board is None:
        out.complete = True
        return out
    if cur.get("board") != board:
        previous = None
        if cur.get("board"):
            previous = dict(board=cur["board"], page=cur.get("page", 1), last=cur.get("last", 0))
        cur.clear()
        cur.update(board=board, page=1, last=0, previous=previous)
    budget = pages - 1
    for key in ("previous", None):
        target = cur.get("previous") if key else cur
        if not target:
            continue
        # Reread the page before the cursor: a deleted comment shifts later comments back one page.
        page = max(1, target["page"] - 1)
        while budget > 0:
            directives, n, got, top = comment_page(forge, data, target["board"], page)
            budget -= 1
            out.calls += 1
            out.size += got
            out.directives += [d for d in directives if d[1] > target.get("last", 0)]
            target["last"] = max(target.get("last", 0), top)
            if n < PAGE:
                target["page"] = page
                if key:
                    cur["previous"] = None
                else:
                    out.complete = True
                break
            page += 1
            target["page"] = page
        if key and cur.get("previous"):
            return out
    return out


# --- forge: pull requests -------------------------------------------------

PR_FIELDS = (
    "number state headRefOid mergeable reviewDecision "
    "commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } "
    "reviewThreads(first: 100) { nodes { isResolved } }"
)


@dataclass
class PullRead:
    evidence: dict  # pr -> facts
    cursor: dict
    complete: bool
    calls: int = 0
    size: int = 0


def read_prs(forge, data, cursor, numbers, pages=None, page=None) -> PullRead:
    pages, page = pages or PAGES, page or PAGE
    owner, name = data["repository"].split("/", 1)
    offset = int((cursor or {}).get("offset", 0))
    if offset >= len(numbers):
        offset = 0
    out = PullRead({}, dict(offset=offset), False)
    for _ in range(pages):
        chunk = numbers[offset : offset + page]
        if not chunk:
            out.complete = True
            offset = 0
            break
        fields = " ".join(f"p{n}: pullRequest(number: {int(n)}) {{ {PR_FIELDS} }}" for n in chunk)
        query = f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {fields} }} }}"
        r = forge.graphql(query, dict(owner=owner, name=name))
        out.calls += 1
        out.size += r.size
        repo = (r.body.get("data") or {}).get("repository") or {}
        for n in chunk:
            node = repo.get(f"p{n}")
            if not isinstance(node, dict) or node.get("number") != n:
                continue  # Never clear work from a missing or partial answer.
            commits = ((node.get("commits") or {}).get("nodes") or [{}])[-1] or {}
            rollup = ((commits.get("commit") or {}).get("statusCheckRollup") or {}).get("state")
            threads = (node.get("reviewThreads") or {}).get("nodes") or []
            out.evidence[n] = dict(
                head=node.get("headRefOid"),
                state=node.get("state"),
                mergeable=node.get("mergeable"),
                review=node.get("reviewDecision"),
                ci=rollup,
                unresolved=sum(1 for t in threads if isinstance(t, dict) and not t.get("isResolved")),
            )
        offset += len(chunk)
        if offset >= len(numbers):
            out.complete = True
            offset = 0
            break
    out.cursor = dict(offset=offset)
    return out

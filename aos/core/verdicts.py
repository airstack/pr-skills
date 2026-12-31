"""Project current-head verdicts independently of the PR lifecycle."""

import json
import re
from dataclasses import dataclass
from . import claims, mail
from .polling import FAILED, PASSING

REVIEWS = {"approved", "approved-comment", "changes_requested", "commented"}
MARK = "<!-- aos:review "
REQUEST = re.compile(
    r"Changes requested \(review comment\)\r?\n" + MARK
    + r"verdict=changes_requested seat=(s[0-9a-f]{32}) operation=([0-9a-f]{32}) -->\r?\n\r?\n"
)


def stamp(verdict, seat, operation, body, *, native=False):
    """Mark a published review. The operation makes each body unique.

    A verdict that GitHub shows only as a comment also gets a visible title.
    The state on GitHub decides every other review, so its marker is only an identity.
    """
    # The text can quote a marker. Only the marker at the top may stay valid.
    body = body.replace(MARK, "<!-- aos-review ")
    title, reader = "Approved (comment sign-off)", ""
    if verdict == "changes_requested" and not native:
        title, reader = "Changes requested (review comment)", f"seat={seat} "
    elif verdict != "approved-comment":
        # Another prefix: a change request that quotes this line must still import as one.
        mark = f"<!-- aos:review-id {operation} -->"
        # GitHub may drop a body that holds only a comment. Then no inspection could find it.
        empty = verdict == "approved" and not body.strip()
        return f"Approved.\n\n{mark}" if empty else f"{mark}\n\n{body}"
    return f"{title}\n{MARK}verdict={verdict} {reader}operation={operation} -->\n\n{body}"


def stamped(body):
    """Return the seat and operation of a marked change request, else None."""
    match = REQUEST.match(body or "")
    return match.groups() if match and body.count(MARK) == 1 else None


def owners(db, topic, role="owner", *, include_completed=False):
    # A finished assignment ends the creator's implicit interest in this work.
    # Another active claim on the PR or its issues still takes precedence.
    return {
        row[0]
        for row in db.execute(
            """WITH work AS (
              SELECT claimant,status FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
              WHERE role=? AND (s.topic=? OR s.topic IN (SELECT issue FROM issue_links WHERE pr=?))
           )
           SELECT id FROM seats WHERE (retired IS NULL OR auto_memberships IS NOT NULL) AND id IN (
              SELECT claimant FROM work WHERE status='claimed' OR (? AND status='done')
              UNION SELECT actor FROM workflow WHERE topic=? AND category='created'
                AND NOT EXISTS (SELECT 1 FROM work WHERE claimant=actor AND status='done')
           )""",
            (role, topic, topic, include_completed, topic),
        )
    }


def local(db, topic, head):
    """Order reviews as GitHub accepted them. An inspection can confirm an older one late."""
    rows = db.execute(
        """SELECT w.*,s.alias FROM workflow w LEFT JOIN seats s ON s.id=w.actor
        WHERE w.topic=? AND w.head=? AND category IN ('review','check')
        ORDER BY w.at,w.rowid""",
        (topic, head),
    ).fetchall()
    number = lambda row: row["category"] == "review" and json.loads(row["detail"]).get("review_id")
    return accepted_order(rows, number)


def accepted_order(rows, number):
    accepted = iter(sorted(filter(number, rows), key=number))
    return [next(accepted) if number(row) else row for row in rows]


def superseded(db, topic, actor, review_id):
    """A later verdict of this seat, on any head, was confirmed before this one."""
    return review_id and db.execute(
        """SELECT 1 FROM workflow WHERE topic=? AND actor=? AND category='review'
           AND json_extract(detail,'$.verdict')!='commented' AND json_extract(detail,'$.review_id')>?""",
        (topic, actor, review_id),
    ).fetchone()


def current(db, topic, head, *, details=None, evidence=None):
    """Last decisive review per seat or login, last result per check context."""
    reviews, checks, mirrored, latest = {}, {}, {}, {}
    status_ids = {}
    for row in local(db, topic, head):
        data = json.loads(row["detail"])
        state = data["verdict"]
        if row["category"] == "check":
            # A confirmed GitHub publication can be ahead of the cached status feed.
            proof = data.get("proof") or ""
            number = proof.partition(" · ")[2]
            status_ids[data["context"]] = int(number) if number.isdecimal() else 0
            checks[data["context"]] = state
            if details is not None:
                details[data["context"]] = dict(data, type="status", publisher=row["alias"])
            continue
        if data["url"]:
            mirrored[data["url"]] = row["actor"]
        if state in ("approved", "approved-comment", "changes_requested"):
            reviews[row["actor"]] = (row["alias"] or row["actor"], state)
            latest[row["actor"]] = data["url"]
            if evidence is not None:
                evidence[row["actor"]] = (row["alias"], state, data["url"])
        elif state == "commented" and reviews.get(row["actor"], (None, None))[1] == "approved-comment":
            # On a shared account a plain comment is how a reader asks for changes.
            reviews.pop(row["actor"])
            if evidence is not None:
                evidence[row["actor"]] = (row["alias"], state, data["url"])
        elif evidence is not None and row["category"] == "review" and state == "commented":
            evidence.setdefault(row["actor"], (row["alias"], state, data["url"]))
    publications = {}
    if details is not None:
        publications = {(name, row.get("proof")): row["publisher"] for name, row in details.items()}
    for kind, raw, obj in db.execute(
        """SELECT kind,details,object FROM facts WHERE topic=? AND deleted=0
        AND kind IN ('review','check') AND json_extract(details,'$.head')=?
        ORDER BY updated, CAST(substr(object,instr(object,':')+1) AS INTEGER)""",
        (topic, head),
    ):
        data = json.loads(raw)
        state = data["state"].lower()
        if kind == "check":
            if (obj.startswith("status:") and obj[7:].isdecimal()
                    and int(obj[7:]) < status_ids.get(data["name"], 0)):
                continue
            checks[data["name"]] = state
            if details is not None:
                if data.get("type") == "status":
                    proof = f"{state} · {obj.removeprefix('status:')}"
                    data["publisher"] = publications.get((data["name"], proof))
                details[data["name"]] = data
        elif data.get("url") in mirrored:
            if state == "dismissed":
                actor = mirrored[data["url"]]
                if latest.get(actor) == data["url"]:
                    reviews.pop(actor, None)
                    if evidence is not None:
                        evidence[actor] = (evidence[actor][0], state, data["url"])
        elif seat := data.get("seat"):
            # Imported text can only open a request. A login never contains a colon.
            actor = "remote:seat:" + seat
            reviews[actor] = (data["author"], state)
            if evidence is not None:
                evidence[actor] = (data["author"], state, data.get("url"))
        elif state in ("approved", "changes_requested", "dismissed") and data.get(
            "author"
        ) not in (None, "unknown"):
            actor = "remote:" + data["author"].casefold()
            reviews[actor] = (data["author"], state)
            if evidence is not None:
                evidence[actor] = (data["author"], state, data.get("url"))
        elif evidence is not None and state == "commented" and data.get("author"):
            evidence.setdefault("remote:" + data["author"].casefold(),
                                (data["author"], state, data.get("url")))
    return reviews, checks


DECISIVE = ("approved", "approved-comment", "changes_requested", "dismissed")


@dataclass
class Verdict:
    key: str
    ref: str
    number: int
    state: str
    head: str
    url: str
    name: str
    open: bool = False
    outcome: str = ""
    recorded: float = 0


def requests(db, topic, *, reviewer=None):
    """Every recorded change request, with its outcome. The preview and the report share this decision.

    A request ends when the same seat gives a later decisive verdict, on the same head or on a newer one, or when
    GitHub shows it as dismissed. An unmarked imported review belongs to its login instead of a seat.
    A closed or merged PR has no open request. After a reopen, an unanswered request is open again.
    Each seat has at most one open request: its latest.
    """
    decided, urls = {}, set()
    rows = db.execute(
        """SELECT w.event,w.head,w.detail,w.actor,s.alias,w.at FROM workflow w LEFT JOIN seats s ON s.id=w.actor
           WHERE w.topic=? AND w.category='review' AND (? IS NULL OR w.actor=?)
           ORDER BY w.at,w.rowid""", (topic, reviewer, reviewer)
    ).fetchall()
    for row in accepted_order(rows, lambda row: json.loads(row["detail"]).get("review_id")):
        data = json.loads(row["detail"])
        if data["url"]:
            urls.add(data["url"])
        if data["verdict"] in DECISIVE:
            decided.setdefault(row["actor"], []).append(Verdict(
                row["actor"], row["event"], data.get("review_id") or 0, data["verdict"], row["head"],
                data["url"], row["alias"] or row["actor"], recorded=row["at"]))
    dismissed = set()
    # A dismissal can lack a seat marker. Match it to the local review by URL.
    for raw, obj, recorded in db.execute(
        """SELECT details,object,coalesce((
               SELECT min(o.observed) FROM observations o WHERE o.host=f.host
               AND o.resource=f.resource AND o.object=f.object),f.seen)
           FROM facts f WHERE topic=? AND kind='review' AND deleted=0
           AND (? IS NULL OR json_extract(details,'$.seat')=? OR lower(json_extract(details,'$.state'))='dismissed')
           ORDER BY updated, CAST(substr(object,instr(object,':')+1) AS INTEGER)""", (topic, reviewer, reviewer)
    ):
        data = json.loads(raw)
        state, url, author = data["state"].lower(), data.get("url"), data.get("author")
        if state == "dismissed" and url:
            dismissed.add(url)
        if reviewer is not None and data.get("seat") != reviewer:
            continue
        if url in urls or state not in DECISIVE:
            continue
        number = obj.rpartition(":")[2]
        number = int(number) if number.isdecimal() else 0
        if seat := data.get("seat"):
            # The marker names the seat, so a later verdict that this store recorded ends the request.
            known = db.execute("SELECT alias FROM seats WHERE id=?", (seat,)).fetchone()
            line = decided.setdefault(seat, [])
            place = next((i for i, v in enumerate(line) if v.number > number), len(line))
            line.insert(place, Verdict(seat, obj, number, state, data["head"], url, known and known[0] or author,
                                       recorded=recorded))
        elif author not in (None, "unknown"):
            key = "remote:" + author.casefold()
            decided.setdefault(key, []).append(Verdict(key, obj, number, state, data["head"], url, author))
    ended = db.execute(
        "SELECT 1 FROM topics WHERE id=? AND (verdict IN ('merged','closed') OR ended_at IS NOT NULL)", (topic,)
    ).fetchone()
    found = []
    for key, line in decided.items():
        for request, later in zip(line, [*line[1:], None]):
            if request.state != "changes_requested":
                continue
            if request.url in dismissed:
                request.outcome = "dismissed on GitHub"
            elif later:
                what = "a review that was later dismissed" if later.state == "dismissed" else later.state
                request.outcome = f"closed by {what} at {(later.head or 'unknown')[:7]}"
            elif ended:
                request.outcome = "closed with the PR"
            else:
                request.open = True
                request.outcome = "not reviewed again since"
                if db.execute("SELECT 1 FROM seats WHERE id=? AND retired IS NOT NULL AND auto_memberships IS NULL",
                              (key,)).fetchone():
                    request.outcome += " · reviewer retired for good"
            found.append(request)
    return found


def notify(tx, topic, head, verdict, actor=None, *, news=False, told_seat=None, keep=True):
    db = tx.db
    followers = mail.followers(tx, topic, verdict)
    audience = owners(db, topic, tx.routing.assignment_role) | followers.keys()
    launchers = set()
    if actor and verdict in REVIEWS:
        # The seat that launched a reader needs its verdict. A child's check
        # results are its own work; its supervisor waits for its report.
        # A lane or board seat stands on its own: its parent did not ask for this review.
        launchers.update(
            r[0]
            for r in db.execute(
                """SELECT p.id FROM seats s JOIN seats p ON p.id=s.parent
                   WHERE s.id=? AND coalesce(s.role,'') NOT IN (SELECT value FROM json_each(?))
                   AND (p.retired IS NULL OR p.auto_memberships IS NOT NULL)""",
                (actor, json.dumps(list(tx.routing.scope_roles.values()))),
            )
        )
        audience |= launchers
    audience.discard(told_seat)
    # A merged PR needs no act from its owner, unless a reviewer objects. A closed one can reopen.
    merged = verdict in REVIEWS - {"changes_requested"} and db.execute(
        "SELECT 1 FROM topics WHERE id=? AND verdict='merged'", (topic,)
    ).fetchone()
    waking = set()
    # Two seats can give the same verdict on one head. Their names keep the notices apart.
    alias = actor and db.execute("SELECT alias FROM seats WHERE id=?", (actor,)).fetchone()
    by = f" · by {alias[0]}" if alias else ""
    for seat in audience:
        wake = followers.get(seat, not merged or seat in launchers)
        if news or not wake:
            mail.news(tx, seat, topic, verdict, f"{verdict} · {head}", wake=wake)
            if wake:
                waking.add(seat)
        else:
            urgent = verdict in (
                "approved", "approved-comment", "changes_requested", "failure", "error", "merge conflict"
            ) and bool(db.execute(
                f"""SELECT 1 FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
                   JOIN threads t ON t.seat=a.claimant AND {claims.t3_sql("t.provider")}
                   WHERE a.claimant=? AND a.status='claimed' AND x.topic=?""", (seat, topic)
            ).fetchone())
            mail.notice(tx, seat, f"{topic} · {verdict} · {head}{by}", urgent=urgent, reason="pr-result")
    ended = mail.complete_follows(tx, topic, head, verdict, told_seat=told_seat, keep=keep)
    # A completed follow already queued its own notice for this result.
    for seat in waking - {who for who, _, _ in ended}:
        mail.wake_news(tx, seat)
    return ended


def checked(tx, topic, head, actor=None, *, told_seat=None):
    _, checks = current(tx.db, topic, head)
    if checks and all(value in PASSING for value in checks.values()):
        return notify(tx, topic, head, "green", actor, news=True, told_seat=told_seat)
    return []


def pending(tx, topic, head, actor=None):
    # Pending publications have never completed a changed follow.
    for (seat,) in tx.db.execute(
        """SELECT DISTINCT seat FROM subscriptions JOIN seats ON seats.id=seat
           WHERE topic=? AND condition!='changed' AND retired IS NULL""",
        (topic,),
    ):
        if seat != actor:
            mail.news(tx, seat, topic, "pending", f"pending · {head}", wake=False)


def polled_checks(tx, topic):
    """Compare complete scans, including changes committed on earlier pages."""
    row = tx.db.execute(
        """UPDATE topics SET checks_dirty=0 WHERE id=? AND checks_dirty
           RETURNING head,verdict,last_checks""",
        (topic,),
    ).fetchone()
    if not row or row["verdict"] in ("merged", "closed"):
        return
    head = row["head"]
    _, checks = current(tx.db, topic, head)
    old_head, previous = json.loads(row["last_checks"]) if row["last_checks"] else (None, {})
    if head != old_head:
        previous = {}
    if checks == previous:
        return
    tx.db.execute(
        "UPDATE topics SET last_checks=? WHERE id=?", (json.dumps((head, checks)), topic)
    )
    if not tx.db.execute(
        "SELECT 1 FROM subscriptions WHERE topic=? LIMIT 1", (topic,)
    ).fetchone():
        return
    if any(state in FAILED and previous.get(name) != state for name, state in checks.items()):
        notify(tx, topic, head, "failure", news=True)
    elif checks and all(state in PASSING for state in checks.values()):
        notify(tx, topic, head, "green", news=True)
    elif any(state not in PASSING | FAILED for state in checks.values()):
        pending(tx, topic, head)

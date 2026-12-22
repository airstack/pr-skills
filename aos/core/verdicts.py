"""Project current-head verdicts independently of the PR lifecycle."""

import json
import re
from . import mail

PASSING = {"success", "neutral", "skipped"}
REVIEWS = {"approved", "approved-comment", "changes_requested", "commented"}
FAILED = {
    "failure",
    "error",
    "timed_out",
    "action_required",
    "startup_failure",
    "cancelled",
    "stale",
}
# First line of a review comment that carries a verdict. The marker is the second line.
COMMENT_LINES = {
    "approved-comment": "Approved (comment sign-off)",
    "changes_requested": "Changes requested (review comment)",
}
COMMENT_VERDICT = re.compile(
    r"\A([^\r\n]*)\r?\n<!-- aos:review verdict=([a-z_-]+)(?: seat=([\w-]+))? -->(?:\r?\n|\Z)"
)


def stamp(verdict, seat, body):
    """Name the seat, because readers can share one account."""
    reader = f" seat={seat}" if seat and seat != "system" else ""
    return f"{COMMENT_LINES[verdict]}\n<!-- aos:review verdict={verdict}{reader} -->\n\n{body}"


def stamped(body):
    """Return the verdict and seat of a marked review comment, else two empty strings."""
    match = COMMENT_VERDICT.match(body or "")
    if match and COMMENT_LINES.get(match[2]) == match[1]:
        return match[2], match[3] or ""
    return "", ""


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
    return db.execute(
        """SELECT w.*,s.alias FROM workflow w LEFT JOIN seats s ON s.id=w.actor
        WHERE w.topic=? AND w.head=? AND category IN ('review','check')
        ORDER BY w.at,w.rowid""",
        (topic, head),
    )


def current(db, topic, head, *, details=None, evidence=None):
    """Last decisive review per seat or login, last result per check context."""
    reviews, checks, mirrored, latest, decided = {}, {}, {}, {}, {}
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
        elif state in ("approved", "approved-comment", "changes_requested"):
            reviews[row["actor"]] = (row["alias"] or row["actor"], state)
            latest[row["actor"]] = data["url"]
            decided[row["actor"]] = row["at"]
            if evidence is not None:
                evidence[row["actor"]] = (row["alias"], state, data["url"])
            if data["url"]:
                mirrored[data["url"]] = row["actor"]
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
    for kind, raw, obj, at in db.execute(
        """SELECT kind,details,object,unixepoch(updated,'subsec') FROM facts WHERE topic=? AND deleted=0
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
                if latest[actor] == data["url"]:
                    reviews.pop(actor, None)
                    if evidence is not None:
                        evidence[actor] = (evidence[actor][0], state, data["url"])
        elif reader := data.get("reader"):
            # A marked comment names its seat. Only the newest verdict of that seat counts.
            if decided.get(reader, 0) > (at or 0):
                continue
            actor = "remote:" + reader
            for key in (reader, actor):
                reviews.pop(key, None)
                if evidence is not None:
                    evidence.pop(key, None)
            if state == "changes_requested":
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


def notify(tx, topic, head, verdict, actor=None, *, news=False, told_seat=None, keep=True):
    db = tx.db
    followers = mail.followers(tx, topic, verdict)
    audience = owners(db, topic, tx.routing.assignment_role) | followers.keys()
    if actor and verdict in REVIEWS:
        # The seat that launched a reader needs its verdict. A child's check
        # results are its own work; its supervisor waits for its report.
        audience.update(
            r[0]
            for r in db.execute(
                """SELECT p.id FROM seats s JOIN seats p ON p.id=s.parent
                   WHERE s.id=? AND (p.retired IS NULL OR p.auto_memberships IS NOT NULL)""",
                (actor,),
            )
        )
    audience.discard(told_seat)
    for seat in audience:
        wake = followers.get(seat, True)
        if news or not wake:
            mail.news(tx, seat, topic, verdict, f"{verdict} · {head}", wake=wake)
        else:
            mail.notice(tx, seat, f"{topic} · {verdict} · {head}")
    return mail.complete_follows(tx, topic, head, verdict, told_seat=told_seat, keep=keep)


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
